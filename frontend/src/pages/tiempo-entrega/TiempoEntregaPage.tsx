import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, Download, Loader2, RefreshCw } from "lucide-react";
import {
  ETIQUETA_ALERTA, tiempoEntregaApi, type GuiaTiempoEntrega, type ResumenZona, type TrackingCorrida,
} from "@/api/tiempoEntrega";

const SIN_ZONA = "Sin zona";

type FiltroCumple = "todas" | "cumple" | "no_cumple" | "sin_tracking" | "con_alerta"
  | "cumple_24h" | "no_cumple_24h" | "pendiente_24h";

function hoyBogota(): string {
  // en-CA da AAAA-MM-DD
  return new Date().toLocaleDateString("en-CA", { timeZone: "America/Bogota" });
}

function haceDias(dias: number): string {
  const d = new Date(`${hoyBogota()}T12:00:00`);
  d.setDate(d.getDate() - dias);
  return d.toLocaleDateString("en-CA");
}

function formatoFechaHora(iso: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("es-CO", {
    timeZone: "America/Bogota", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit",
  });
}

function horas(v: number | null) {
  return v === null ? "—" : v.toLocaleString("es-CO", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

function Tarjeta({ titulo, valor, detalle, tono = "" }: {
  titulo: string; valor: string; detalle?: string; tono?: string;
}) {
  return (
    <div className="rounded-lg border bg-white px-4 py-3">
      <p className="text-xs text-gray-500">{titulo}</p>
      <p className={`text-2xl font-semibold ${tono}`}>{valor}</p>
      {detalle && <p className="text-xs text-gray-400">{detalle}</p>}
    </div>
  );
}

// Las alertas que se revisan (sin tracking ya tiene su propia etiqueta en "Cumple")
function alertasRevisar(g: GuiaTiempoEntrega) {
  return g.alertas.filter((a) => a !== "sin_tracking");
}

function porcentaje(v: number | null) {
  return v === null ? "—" : `${v.toLocaleString("es-CO")} %`;
}

function tonoMeta(v: number | null, meta: number) {
  if (v === null) return "text-gray-500";
  return v < meta ? "text-red-700" : "text-green-700";
}

function EtiquetaCumple({ g, cumple, sinDato }: {
  g: GuiaTiempoEntrega; cumple: boolean | null; sinDato: string;
}) {
  if (g.alertas.includes("negativo"))
    return <span className="rounded px-1.5 text-xs bg-gray-100 text-gray-500">No se mide</span>;
  if (cumple === null) return <span className="rounded px-1.5 text-xs bg-gray-100 text-gray-500">{sinDato}</span>;
  return cumple
    ? <span className="rounded px-1.5 text-xs bg-green-100 text-green-800">Sí</span>
    : <span className="rounded px-1.5 text-xs bg-red-100 text-red-800">No</span>;
}

function errorDe(e: unknown, def: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" ? d : def;
}

/** Botón "Consultar tracking pendiente": corre en iMile (solo lectura) las guías del rango
 *  que aún no tienen tracking, con las reglas de la corrida automática, y refresca el informe. */
function PanelTracking({ desde, hasta, habilitado }: { desde: string; hasta: string; habilitado: boolean }) {
  const qc = useQueryClient();
  const [error, setError] = useState("");
  const pendientes = useQuery({
    queryKey: ["tiempo-entrega", "tracking-pendientes", desde, hasta],
    queryFn: () => tiempoEntregaApi.trackingPendientes(desde, hasta).then((r) => r.data),
    enabled: habilitado,
  });
  const estado = useQuery({
    queryKey: ["tiempo-entrega", "tracking-estado"],
    queryFn: () => tiempoEntregaApi.trackingEstado().then((r) => r.data),
    refetchInterval: (q) => (q.state.data?.en_curso ? 4000 : false),
  });
  const c = estado.data;

  // Al terminar una corrida se recalcula el informe (y lo pendiente)
  const previo = useRef<boolean | undefined>(undefined);
  useEffect(() => {
    if (previo.current && c && !c.en_curso) qc.invalidateQueries({ queryKey: ["tiempo-entrega"] });
    previo.current = c?.en_curso;
  }, [c, qc]);

  const correr = useMutation({
    mutationFn: () => tiempoEntregaApi.consultarTracking(desde, hasta).then((r) => r.data),
    onSuccess: (d) => {
      setError("");
      qc.setQueryData<TrackingCorrida>(["tiempo-entrega", "tracking-estado"], d);
    },
    onError: (e) => setError(errorDe(e, "No se pudo iniciar la consulta de tracking")),
  });

  const enCurso = !!c?.en_curso || correr.isPending;
  const n = pendientes.data?.pendientes ?? 0;
  const pct = c && c.total ? Math.round((100 * c.procesadas) / c.total) : 0;

  return (
    <div className="space-y-2 rounded-lg border bg-white px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-gray-600">
          {enCurso ? (
            <span className="flex items-center gap-2">
              <Loader2 size={16} className="animate-spin text-primary" />
              Consultando tracking en iMile{c?.desde ? ` (${c.desde} a ${c.hasta})` : ""}: {c?.procesadas ?? 0} de{" "}
              {c?.total ?? n} · {c?.guardadas ?? 0} guardadas · ~2,5 s por guía
            </span>
          ) : pendientes.data ? (
            n > 0
              ? <span><b>{n.toLocaleString("es-CO")}</b> guías del rango sin tracking (de más de 24 h desde la bodega).</span>
              : <span>Todas las guías del rango que lo necesitan ya tienen tracking.</span>
          ) : (
            "Calculando guías sin tracking…"
          )}
        </div>
        <button
          onClick={() => correr.mutate()}
          disabled={!habilitado || enCurso || n === 0 || pendientes.data?.activo === false}
          title={pendientes.data?.activo === false ? "La consulta de tracking está apagada (IMILE_TRACKING_ACTIVO)" : ""}
          className="flex items-center gap-1.5 rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50"
        >
          <RefreshCw size={16} className={enCurso ? "animate-spin" : ""} /> Consultar tracking pendiente
        </button>
      </div>
      {enCurso && c && c.total > 0 && (
        <div className="h-1.5 w-full overflow-hidden rounded bg-gray-100">
          <div className="h-full bg-primary transition-all" style={{ width: `${pct}%` }} />
        </div>
      )}
      {!enCurso && c?.terminada && (
        <p className={`text-xs ${c.detenida ? "text-amber-700" : "text-gray-500"}`}>
          Última consulta ({formatoFechaHora(c.terminada)}): {c.guardadas} guardadas
          {c.sin_tracking ? ` · ${c.sin_tracking} que iMile no encontró` : ""}
          {c.errores ? ` · ${c.errores} con error` : ""}
          {c.detenida ? ` · se detuvo: ${c.detenida} (${c.sin_consultar} quedan para la próxima)` : ""}
        </p>
      )}
      {error && (
        <div className="flex items-center gap-2 text-sm text-red-700"><AlertCircle size={16} /> {error}</div>
      )}
    </div>
  );
}

function TablaZonas({ zonas, ans, ans24, meta24, zonaSel, onZona }: {
  zonas: ResumenZona[]; ans: number; ans24: number; meta24: number; zonaSel: string; onZona: (z: string) => void;
}) {
  if (!zonas.length) return null;
  return (
    <div className="rounded-lg border bg-white overflow-hidden">
      <div className="px-4 py-2 border-b bg-gray-50">
        <h2 className="text-sm font-semibold">Por zona de distribución</h2>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-gray-500">
            <tr>
              <th className="text-left px-3 py-2 font-medium">Zona</th>
              <th className="text-right px-3 py-2 font-medium">Guías</th>
              <th className="text-right px-3 py-2 font-medium">Cumplen ({ans} h)</th>
              <th className="text-right px-3 py-2 font-medium">Cumplen ({ans24} h, meta {meta24} %)</th>
              <th className="text-right px-3 py-2 font-medium">Real prom. (h)</th>
              <th className="text-right px-3 py-2 font-medium">Ajustado prom. (h)</th>
              <th className="text-right px-3 py-2 font-medium">P90 ajustado (h)</th>
              <th className="text-right px-3 py-2 font-medium">Con devoluciones</th>
              <th className="text-right px-3 py-2 font-medium">Sin tracking</th>
            </tr>
          </thead>
          <tbody>
            {zonas.map((z) => (
              <tr key={z.zona} onClick={() => onZona(zonaSel === z.zona ? "" : z.zona)}
                  className={`border-t cursor-pointer hover:bg-gray-50 ${zonaSel === z.zona ? "bg-blue-50" : ""}`}
                  title="Filtrar las guías de esta zona">
                <td className={`px-3 py-1.5 ${z.zona === SIN_ZONA ? "text-gray-400" : "font-medium"}`}>{z.zona}</td>
                <td className="px-3 py-1.5 text-right">{z.total.toLocaleString("es-CO")}</td>
                <td className={`px-3 py-1.5 text-right ${
                  z.porcentaje_cumple !== null && z.porcentaje_cumple < 95 ? "text-red-700" : "text-green-700"}`}>
                  {porcentaje(z.porcentaje_cumple)} <span className="text-xs text-gray-400">({z.cumplen}/{z.medidas})</span>
                </td>
                <td className={`px-3 py-1.5 text-right ${tonoMeta(z.porcentaje_cumple_24h, meta24)}`}>
                  {porcentaje(z.porcentaje_cumple_24h)}{" "}
                  <span className="text-xs text-gray-400">
                    ({z.cumplen_24h}/{z.medidas_24h}{z.pendientes_24h ? ` · ${z.pendientes_24h} pend.` : ""})
                  </span>
                </td>
                <td className="px-3 py-1.5 text-right">{horas(z.promedio_horas_reales)}</td>
                <td className="px-3 py-1.5 text-right">{horas(z.promedio_horas_ajustadas)}</td>
                <td className="px-3 py-1.5 text-right">{horas(z.p90_horas_ajustadas)}</td>
                <td className="px-3 py-1.5 text-right">{z.con_devoluciones}</td>
                <td className="px-3 py-1.5 text-right">{z.sin_tracking || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function TiempoEntregaPage() {
  const [desde, setDesde] = useState(haceDias(7));
  const [hasta, setHasta] = useState(hoyBogota());
  const [filtro, setFiltro] = useState<FiltroCumple>("todas");
  const [busqueda, setBusqueda] = useState("");
  const [zona, setZona] = useState("");
  const [descargando, setDescargando] = useState(false);
  const [error, setError] = useState("");

  const rangoValido = Boolean(desde && hasta && desde <= hasta);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["tiempo-entrega", desde, hasta],
    queryFn: () => tiempoEntregaApi.listar(desde, hasta).then((r) => r.data),
    enabled: rangoValido,
  });

  const filtradas = useMemo(() => {
    const q = busqueda.trim().toUpperCase();
    return (data?.guias ?? []).filter((g) =>
      (filtro === "todas" ||
        (filtro === "cumple" && g.cumple === true) ||
        (filtro === "no_cumple" && g.cumple === false) ||
        (filtro === "sin_tracking" && g.cumple === null) ||
        (filtro === "cumple_24h" && g.cumple_24h === true && !g.alertas.includes("negativo")) ||
        (filtro === "no_cumple_24h" && g.cumple_24h === false) ||
        (filtro === "pendiente_24h" && g.cumple_24h === null) ||
        (filtro === "con_alerta" && alertasRevisar(g).length > 0)) &&
      (!zona || (g.zona ?? SIN_ZONA) === zona) &&
      (!q || g.serial.toUpperCase().includes(q) || (g.mensajero ?? "").toUpperCase().includes(q)),
    );
  }, [data, filtro, busqueda, zona]);

  async function descargar() {
    setDescargando(true);
    setError("");
    try {
      const r = await tiempoEntregaApi.descargarExcel(desde, hasta);
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `tiempo_entrega_${desde}_${hasta}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setError("Error al generar el archivo");
    } finally {
      setDescargando(false);
    }
  }

  const r = data?.resumen;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Tiempo de entrega iMile</h1>
          <p className="text-sm text-gray-500">
            Guías entregadas en el rango (por fecha de entrega). Tiempo real = horas seguidas desde la llegada
            a la estación hasta la entrega. Cumple si el tiempo real menos {data?.descuento_horas ?? 24} h por
            cada devolución ({(data?.descuento_reprogramacion_horas ?? 120) / 24} días si es una reprogramación),
            sin bajar de 0, es de {data?.ans_horas ?? 48} h o menos. Segundo ANS: el {data?.meta_24_porcentaje ?? 90} % de las guías
            en {data?.ans_24_horas ?? 24} h o menos, con los mismos descuentos. El tracking solo se revisa si pasan
            más de {data?.ans_24_horas ?? 24} h desde el escaneo en bodega; si no, la guía cumple y se mide desde
            la bodega.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="text-sm text-gray-600">Desde</label>
          <input type="date" value={desde} max={hasta} onChange={(e) => setDesde(e.target.value)}
                 className="border rounded px-2 py-1.5 text-sm" />
          <label className="text-sm text-gray-600">Hasta</label>
          <input type="date" value={hasta} min={desde} onChange={(e) => setHasta(e.target.value)}
                 className="border rounded px-2 py-1.5 text-sm" />
          <button
            onClick={descargar}
            disabled={descargando || !data || data.resumen.total === 0}
            className="flex items-center gap-1.5 rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50"
          >
            <Download size={16} /> {descargando ? "Generando…" : "Excel"}
          </button>
        </div>
      </div>

      {!rangoValido && <p className="text-sm text-red-700">La fecha final no puede ser anterior a la inicial.</p>}
      {error && (
        <div className="flex items-center gap-2 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
          <AlertCircle size={16} /> {error}
        </div>
      )}
      <PanelTracking desde={desde} hasta={hasta} habilitado={rangoValido} />
      {isLoading && <p className="text-sm text-gray-500">Cargando…</p>}
      {isError && (
        <div className="flex items-center gap-2 rounded bg-red-50 px-3 py-2 text-sm text-red-700">
          <AlertCircle size={16} /> No se pudo cargar el informe.
        </div>
      )}

      {data && r && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
            <Tarjeta
              titulo={`Cumplen el ANS (${data.ans_horas} h)`}
              valor={porcentaje(r.porcentaje_cumple)}
              detalle={`${r.cumplen} de ${r.medidas} medidas · sin descuento: ${porcentaje(r.porcentaje_cumple_sin_descuento)}`}
              tono={r.porcentaje_cumple !== null && r.porcentaje_cumple < 95 ? "text-red-700" : "text-green-700"}
            />
            <Tarjeta
              titulo={`Cumplen en ${data.ans_24_horas} h (meta ${data.meta_24_porcentaje} %)`}
              valor={porcentaje(r.porcentaje_cumple_24h)}
              detalle={`${r.cumplen_24h} de ${r.medidas_24h} medidas · sin descuento: ${
                porcentaje(r.porcentaje_cumple_24h_sin_descuento)}${
                r.pendientes_24h ? ` · provisional: ${r.pendientes_24h} pendientes de tracking` : ""}`}
              tono={tonoMeta(r.porcentaje_cumple_24h, data.meta_24_porcentaje)}
            />
            <Tarjeta titulo="Tiempo real promedio" valor={`${horas(r.promedio_horas_reales)} h`}
                     detalle={`Mediana ${horas(r.mediana_horas_reales)} h · P90 ${horas(r.p90_horas_reales)} h`} />
            <Tarjeta titulo="Tiempo ajustado promedio" valor={`${horas(r.promedio_horas_ajustadas)} h`}
                     detalle={`Mediana ${horas(r.mediana_horas_ajustadas)} h · P90 ${horas(r.p90_horas_ajustadas)} h`} />
            <Tarjeta titulo="Guías entregadas" valor={r.total.toLocaleString("es-CO")}
                     detalle={`${r.sin_revisar_tracking.toLocaleString("es-CO")} en ≤ 2 días sin revisar tracking · ${
                       r.sin_tracking ? `${r.sin_tracking} sin tracking todavía` : "ninguna pendiente"}`} />
            <Tarjeta titulo="Con devoluciones" valor={r.con_devoluciones.toLocaleString("es-CO")}
                     detalle={`${porcentaje(r.porcentaje_con_devoluciones)} de las medidas`}
                     tono="text-amber-700" />
          </div>

          {(r.alertas.negativo > 0 || r.alertas.mas_7_dias > 0 || r.alertas.ajuste_al_piso > 0) && (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded bg-amber-50 px-3 py-2 text-sm text-amber-800">
              <AlertCircle size={16} />
              <span className="font-medium">Datos para revisar:</span>
              {(["negativo", "mas_7_dias", "ajuste_al_piso"] as const)
                .filter((a) => r.alertas[a] > 0)
                .map((a) => <span key={a}>{ETIQUETA_ALERTA[a]}: {r.alertas[a]}</span>)}
              {r.alertas.negativo > 0 && <span className="text-xs">(las de llegada posterior no se miden)</span>}
            </div>
          )}

          <TablaZonas zonas={data.por_zona ?? []} ans={data.ans_horas} ans24={data.ans_24_horas}
                      meta24={data.meta_24_porcentaje} zonaSel={zona} onZona={setZona} />

          <div className="rounded-lg border bg-white overflow-hidden">
            <div className="flex flex-wrap items-center gap-2 px-4 py-2 border-b bg-gray-50">
              <h2 className="text-sm font-semibold mr-2">Guías ({filtradas.length})</h2>
              <select value={filtro} onChange={(e) => setFiltro(e.target.value as FiltroCumple)}
                      className="border rounded px-2 py-1 text-sm">
                <option value="todas">Todas</option>
                <option value="cumple">Cumplen {data.ans_horas} h</option>
                <option value="no_cumple">No cumplen {data.ans_horas} h</option>
                <option value="cumple_24h">Cumplen {data.ans_24_horas} h</option>
                <option value="no_cumple_24h">No cumplen {data.ans_24_horas} h</option>
                <option value="pendiente_24h">Pendientes {data.ans_24_horas} h</option>
                <option value="sin_tracking">Sin tracking</option>
                <option value="con_alerta">Con alertas</option>
              </select>
              <select value={zona} onChange={(e) => setZona(e.target.value)} className="border rounded px-2 py-1 text-sm">
                <option value="">Todas las zonas</option>
                {(data.por_zona ?? []).map((z) => <option key={z.zona} value={z.zona}>{z.zona}</option>)}
              </select>
              <input value={busqueda} onChange={(e) => setBusqueda(e.target.value)}
                     placeholder="Buscar guía o mensajero"
                     className="ml-auto border rounded px-2 py-1 text-sm w-56" />
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-gray-500">
                  <tr>
                    <th className="text-left px-3 py-2 font-medium">Guía</th>
                    <th className="text-left px-3 py-2 font-medium">Zona</th>
                    <th className="text-left px-3 py-2 font-medium">Mensajero</th>
                    <th className="text-right px-3 py-2 font-medium">Devoluciones</th>
                    <th className="text-left px-3 py-2 font-medium">Fecha inicial</th>
                    <th className="text-left px-3 py-2 font-medium">Fecha de entrega</th>
                    <th className="text-right px-3 py-2 font-medium">Tiempo real (h)</th>
                    <th className="text-right px-3 py-2 font-medium">Ajustado (h)</th>
                    <th className="text-left px-3 py-2 font-medium">Cumple {data.ans_horas} h</th>
                    <th className="text-left px-3 py-2 font-medium">Cumple {data.ans_24_horas} h</th>
                    <th className="text-left px-3 py-2 font-medium">Alertas</th>
                  </tr>
                </thead>
                <tbody>
                  {filtradas.map((g) => (
                    <tr key={g.serial} className="border-t">
                      <td className="px-3 py-1.5 font-mono">{g.serial}</td>
                      <td className="px-3 py-1.5 whitespace-nowrap">{g.zona ?? <span className="text-gray-400">—</span>}</td>
                      <td className="px-3 py-1.5">
                        {g.mensajero ?? "—"} {g.cod_men && <span className="text-xs text-gray-400">{g.cod_men}</span>}
                      </td>
                      <td className="px-3 py-1.5 text-right">
                        {g.devoluciones ?? "—"}
                        {!!g.reprogramaciones && (
                          <span className="ml-1 text-xs text-amber-600" title="Reprogramaciones: descuentan 5 días">
                            ({g.reprogramaciones} reprog.)
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-1.5 whitespace-nowrap">
                        {formatoFechaHora(g.fecha_inicial)}
                        {g.fuente_inicio === "bodega" && (
                          <span className="ml-1 text-xs text-gray-400"
                                title="≤ 2 días desde el escaneo en bodega: medida desde la bodega, sin hora de llegada del tracking">
                            (bodega)
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-1.5 whitespace-nowrap">{formatoFechaHora(g.fecha_entrega)}</td>
                      <td className="px-3 py-1.5 text-right">{horas(g.horas_reales)}</td>
                      <td className="px-3 py-1.5 text-right">{horas(g.horas_ajustadas)}</td>
                      <td className="px-3 py-1.5"><EtiquetaCumple g={g} cumple={g.cumple} sinDato="Sin tracking" /></td>
                      <td className="px-3 py-1.5"><EtiquetaCumple g={g} cumple={g.cumple_24h} sinDato="Pendiente" /></td>
                      <td className="px-3 py-1.5 text-xs text-amber-700">
                        {alertasRevisar(g).map((a) => ETIQUETA_ALERTA[a]).join(", ")}
                      </td>
                    </tr>
                  ))}
                  {filtradas.length === 0 && (
                    <tr><td colSpan={11} className="px-3 py-6 text-center text-gray-400">
                      No hay guías entregadas en este rango.
                    </td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
