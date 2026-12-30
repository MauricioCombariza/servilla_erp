import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { PackagePlus } from "lucide-react";
import { gestionesApi, type AjusteCiudad, type FisCiudad, type FisOrden } from "@/api/gestiones";
import { personalApi } from "@/api/personal";
import { useAuthStore } from "@/store/authStore";
import { EN_CURSO, ESTADO } from "./PlanillaLlevaSection";

function detalle(e: unknown, porDefecto: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" ? d : porDefecto;
}

const CAMPO = "border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none";

/** Una FIS de la lista: encontrada por la orden, o leída con la pistola (sin ciudades). */
type Fila = FisCiudad & Partial<FisOrden>;

/** Las directas no tienen FIS: se identifican por la orden y el sector. */
const clave = (f: FisCiudad) => f.fis || `${f.orden}|${f.cod_sec}`;

/**
 * Menú `plan` → 1 → Lotes del SCO: crea la planilla de ciudades de un courier. Con las órdenes trae las FIS
 * que van a las ciudades que lleva ese courier; la pistola queda para agregar una suelta.
 * Con ESCRITURA_DIRECTA la escribe el ERP: en vez de FIS y Lote AJ, sectores de una orden y guías sueltas.
 */
export function CrearPlanillaCiudadSection() {
  const { role, pageKeys } = useAuthStore();
  const puede = role === "administrador" || pageKeys.includes("planillas_ciudades_envio");
  const qc = useQueryClient();
  const [codMen, setCodMen] = useState("");
  const [transporta, setTransporta] = useState("");
  const [guia, setGuia] = useState("");
  const [lote, setLote] = useState("");
  const [lectura, setLectura] = useState("");
  const [filas, setFilas] = useState<Fila[]>([]);
  const [quitadas, setQuitadas] = useState<Set<string>>(new Set());
  const [ordenes, setOrdenes] = useState("");
  const [errorFis, setErrorFis] = useState("");
  const [pedirDirecta, setPedirDirecta] = useState(false);
  const [suelta, setSuelta] = useState("");
  const [ajustes, setAjustes] = useState<AjusteCiudad[]>([]);
  const [errorAjuste, setErrorAjuste] = useState("");
  // La pistola lee más rápido que la red: las lecturas se consultan en orden, una por una
  const cola = useRef<Promise<void>>(Promise.resolve());
  const leidas = useRef<Set<string>>(new Set());
  const [consultando, setConsultando] = useState(0);

  const envios = useQuery({
    queryKey: ["ciudad-envios"],
    queryFn: () => gestionesApi.enviosCiudad().then((r) => r.data),
    enabled: puede,
    refetchInterval: (q) => (q.state.data?.envios.some((e) => EN_CURSO.includes(e.estado)) ? 10_000 : 60_000),
  });
  const modo = envios.data?.directa ?? "no";
  const puente = (envios.data?.encendido ?? false) && modo !== "si";
  const encendido = puente || modo !== "no";
  // Sin el puente encendido, en el piloto solo quedan las directas
  const directa = modo === "si" || (modo === "piloto" && (pedirDirecta || !puente));
  const aplicador = useQuery({
    queryKey: ["lleva-aplicador"],
    queryFn: () => gestionesApi.aplicadorLleva().then((r) => r.data),
    enabled: puede && encendido && !directa,
    refetchInterval: 30_000,
  });
  const personal = useQuery({
    queryKey: ["personal", true],
    queryFn: () => personalApi.list({ activo: true }).then((r) => r.data),
    enabled: puede && encendido,
  });
  const couriers = useMemo(
    () => (personal.data ?? []).filter((p) => p.tipo_personal === "courier_externo" && p.codigo)
      .sort((a, b) => a.nombre_completo.localeCompare(b.nombre_completo)),
    [personal.data],
  );
  const ajuste = useQuery({
    queryKey: ["lote-ajuste", lote, codMen],
    queryFn: () => gestionesApi.loteAjuste(lote, codMen).then((r) => r.data),
    enabled: puede && encendido && !directa && /^[1-9]\d{4,5}$/.test(lote) && !!codMen,
    retry: false,
  });

  const cobertura = useQuery({
    queryKey: ["cobertura-courier", codMen],
    queryFn: () => gestionesApi.coberturaCourier(codMen).then((r) => r.data),
    enabled: puede && encendido && !!codMen,
    staleTime: 10 * 60_000,
  });
  const listaOrdenes = [...new Set(ordenes.split(/\D+/).filter(Boolean))];
  const buscar = useMutation({
    mutationFn: () => gestionesApi.fisPorOrden(codMen, listaOrdenes, directa).then((r) => r.data),
    onSuccess: (d) => {
      const nuevas = new Set(d.fis.map(clave));
      // Las leídas con la pistola se conservan
      const sueltas = filas.filter((f) => !f.ciudades && !nuevas.has(clave(f)));
      setFilas([...sueltas, ...d.fis]);
      setQuitadas(new Set(d.fis.filter((f) => !f.marcada).map(clave)));
      leidas.current = new Set([...sueltas, ...d.fis].map(clave));
      setErrorFis("");
    },
  });

  function vaciar() {
    setFilas([]);
    setQuitadas(new Set());
    leidas.current.clear();
    setErrorFis("");
    setAjustes([]);
    setErrorAjuste("");
    buscar.reset();
  }

  // Al terminar una planilla el SCO tarda en mostrarla: se refresca la lista de envío
  const aplicadas = envios.data?.envios.filter((e) => e.estado === "aplicado").length ?? 0;
  useEffect(() => {
    if (aplicadas) qc.invalidateQueries({ queryKey: ["planillas-ciudades"] });
  }, [aplicadas, qc]);

  const crear = useMutation({
    mutationFn: () => directa
      ? gestionesApi.crearCiudadDirecta({
        cod_men: codMen, transporta: transporta.trim(), num_guia: guia.trim(),
        sectores: fis.map(({ orden, cod_sec }) => ({ orden, cod_sec })), ajustes: ajustes.map((a) => a.serial),
      })
      : gestionesApi.crearEnvioCiudad({
        cod_men: codMen, transporta: transporta.trim(), num_guia: guia.trim(), lote_aj: lote,
        fis: fis.map((f) => f.fis),
      }),
    onSuccess: () => {
      vaciar();
      setOrdenes("");
      setGuia("");
      qc.invalidateQueries({ queryKey: ["ciudad-envios"] });
      qc.invalidateQueries({ queryKey: ["lote-ajuste"] });
    },
  });
  const anular = useMutation({
    mutationFn: (id: number) => gestionesApi.anularEnvioCiudad(id),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["ciudad-envios"] });
      qc.invalidateQueries({ queryKey: ["planillas-ciudades"] });
    },
    onError: (e) => alert(detalle(e, "No se pudo anular")),
  });

  if (!puede || !envios.data) return null;
  if (!encendido && envios.data.envios.length === 0) return null;

  function leer() {
    const serial = lectura.trim();
    setLectura("");
    if (!serial) return;
    if (leidas.current.has(serial)) {
      setErrorFis(`La FIS ${serial} ya está en la lista.`);
      return;
    }
    if (!directa) leidas.current.add(serial);
    setErrorFis("");
    setConsultando((n) => n + 1);
    cola.current = cola.current.then(async () => {
      try {
        const f = (await (directa ? gestionesApi.sectorCiudad(serial) : gestionesApi.fisCiudad(serial))).data;
        if (directa && leidas.current.has(clave(f))) {
          setErrorFis(`El sector ${f.cod_sec} de la orden ${f.orden} ya está en la lista.`);
          return;
        }
        leidas.current.add(clave(f));
        setFilas((prev) => [f, ...prev]);
      } catch (e) {
        if (!directa) leidas.current.delete(serial);
        setErrorFis(detalle(e, `No se pudo consultar ${serial}`));
      } finally {
        setConsultando((n) => n - 1);
      }
    });
  }

  function leerAjuste() {
    const codigo = suelta.trim();
    setSuelta("");
    if (!codigo) return;
    setErrorAjuste("");
    setConsultando((n) => n + 1);
    cola.current = cola.current.then(async () => {
      try {
        const a = (await gestionesApi.ajusteCiudad(codigo)).data;
        setAjustes((prev) => prev.some((x) => x.serial === a.serial) ? prev : [a, ...prev]);
      } catch (e) {
        setErrorAjuste(detalle(e, `No se pudo consultar la guía ${codigo}`));
      } finally {
        setConsultando((n) => n - 1);
      }
    });
  }

  function alternar(serial: string) {
    setQuitadas((prev) => {
      const next = new Set(prev);
      if (!next.delete(serial)) next.add(serial);
      return next;
    });
  }

  const fis = filas.filter((f) => !quitadas.has(clave(f)));
  const sobresFis = fis.reduce((t, f) => t + f.sobres, 0);
  const nombreFis = !directa ? "FIS" : fis.length === 1 ? "sector" : "sectores";
  const sobresAjuste = directa ? ajustes.length : ajuste.data?.sobres ?? 0;
  const total = sobresFis + sobresAjuste;
  const listo = !!codMen && !!transporta.trim() && !!guia.trim() && (directa || !!ajuste.data) && total > 0 && !consultando && !buscar.isPending;

  function confirmar() {
    const c = couriers.find((p) => p.codigo === codMen);
    if (confirm(`¿Crear la planilla de ${c?.nombre_completo ?? codMen}?\n\n${fis.length} ${nombreFis} (${sobresFis} sobres) y ` +
      `${sobresAjuste} ${directa ? (sobresAjuste === 1 ? "guía suelta" : "guías sueltas") : `sobres del Lote AJ ${lote}`}.\n${transporta} · guía ${guia}`))
      crear.mutate();
  }

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-4 mb-4">
      <h2 className="text-sm font-semibold text-gray-800 mb-1 flex items-center gap-2">
        <PackagePlus size={16} /> Crear planilla de ciudades
        {!directa && aplicador.data && (
          <span className={`ml-auto text-[11px] font-normal px-2 py-0.5 rounded-full ${aplicador.data.activo ? "bg-green-100 text-green-800" : "bg-red-100 text-red-700"}`}>
            Aplicador del SCO: {aplicador.data.activo ? "activo" : "detenido"}
          </span>
        )}
      </h2>
      {encendido && (
        <>
          <p className="text-xs text-gray-500 mb-3">
            Escoge el courier y escribe las órdenes: salen {directa ? "los sectores" : "las FIS"} de las ciudades que lleva.
            {directa ? " La planilla queda creada de una vez, con su número." : " El SCO crea la planilla y le pone el número."}
          </p>
          {modo === "piloto" && puente && (
            <label className="mb-3 flex items-center gap-2 text-xs text-gray-700">
              <input type="checkbox" checked={pedirDirecta} disabled={buscar.isPending || consultando > 0 || crear.isPending}
                onChange={(e) => { setPedirDirecta(e.target.checked); vaciar(); }} />
              Planilla directa en el ERP (piloto): solo las órdenes ingresadas directo
            </label>
          )}
          <div className="flex flex-wrap gap-2 mb-2">
            <select aria-label="Courier" value={codMen} disabled={buscar.isPending || consultando > 0}
              onChange={(e) => { setCodMen(e.target.value); vaciar(); }} className={`${CAMPO} min-w-[220px]`}>
              <option value="">Courier…</option>
              {couriers.map((p) => (
                <option key={p.id} value={p.codigo}>{p.nombre_completo} · {p.codigo}</option>
              ))}
            </select>
            <input aria-label="Transportadora" placeholder="Transportadora" maxLength={10} value={transporta}
              onChange={(e) => setTransporta(e.target.value.toUpperCase())} className={`${CAMPO} w-40`} />
            <input aria-label="Número de guía" placeholder="Número de guía" maxLength={15} value={guia}
              onChange={(e) => setGuia(e.target.value.toUpperCase())} className={`${CAMPO} w-44`} />
            {!directa && (
              <input aria-label="Lote AJ" placeholder="Lote AJ" inputMode="numeric" maxLength={6} value={lote}
                onChange={(e) => setLote(e.target.value.replace(/\D/g, ""))} className={`${CAMPO} w-28`} />
            )}
          </div>
          {!directa && ajuste.isError && <p className="text-xs text-red-600 mb-2">{detalle(ajuste.error, "No se pudo consultar el Lote AJ")}</p>}
          {!directa && ajuste.data && (
            <p className="text-xs text-gray-600 mb-2">
              Lote AJ {ajuste.data.lote}: {ajuste.data.sobres.toLocaleString()} sobres de este courier.
              {ajuste.data.ya_salieron > 0 && (
                <span className="text-amber-700"> Otros {ajuste.data.ya_salieron.toLocaleString()} ya no están en el lote y no se planillan.</span>
              )}
            </p>
          )}
          {codMen && cobertura.data && (
            <p className="text-xs text-gray-600 mb-2">
              {cobertura.data.length === 0
                ? "A este courier no se le ha mandado nada en los últimos 6 meses: agrega lo que lleve con la pistola."
                : <>Lleva: {cobertura.data.map((d, i) => (
                    <span key={d.departamento} title={d.ciudades.join(", ")}>
                      {i > 0 && " · "}<b className="font-semibold">{d.departamento || "Sin departamento"}</b> ({d.ciudades.length})
                    </span>
                  ))}</>}
            </p>
          )}
          <form onSubmit={(e) => { e.preventDefault(); buscar.mutate(); }} className="flex flex-wrap items-center gap-2 mb-2">
            <input aria-label="Órdenes" placeholder="Órdenes: 124036, 124040…" value={ordenes}
              onChange={(e) => setOrdenes(e.target.value)} className={`${CAMPO} flex-1 min-w-[240px]`} />
            <button type="submit" disabled={!codMen || listaOrdenes.length === 0 || buscar.isPending || consultando > 0}
              className="px-4 py-2 text-sm border border-primary text-primary rounded-lg font-medium disabled:opacity-50">
              {buscar.isPending ? "Buscando…" : directa ? "Traer sectores" : "Traer FIS"}
            </button>
          </form>
          {buscar.isError && <p role="alert" className="text-sm text-red-600 mb-2">{detalle(buscar.error, "No se pudieron consultar las órdenes")}</p>}
          {buscar.data && (
            <div className="text-xs text-gray-600 mb-2 space-y-0.5">
              {buscar.data.sin_pendientes.length > 0 && (
                <p className="text-amber-700">Sin nada por planillar para este courier: {buscar.data.sin_pendientes.join(", ")}.</p>
              )}
              {buscar.data.sin_ficha > 0 && (
                <p className="text-amber-700">
                  {buscar.data.sin_ficha.toLocaleString()} sobres de sus ciudades no tienen FIS impresa: no se planillan.
                </p>
              )}
              {buscar.data.en_envio > 0 && <p>{buscar.data.en_envio} FIS ya van en otra planilla.</p>}
              {buscar.data.otros.length > 0 && (
                <p>
                  Para otros: {buscar.data.otros.map((o) =>
                    `${o.courier ?? o.cod_men ?? "Bogotá o ciudades sin courier"} (${o.fis} ${directa ? (o.fis === 1 ? "sector" : "sectores") : "FIS"}, ${o.sobres.toLocaleString()} sobres)`).join(" · ")}
                </p>
              )}
            </div>
          )}
          {filas.length > 0 && (
            <div className="overflow-auto max-h-96 mb-2">
              <table className="w-full text-xs min-w-[720px]">
                <thead>
                  <tr className="text-left text-gray-500 border-b">
                    <th className="py-1.5 pr-3">Va</th><th className="py-1.5 pr-3">Orden</th>
                    <th className="py-1.5 pr-3">Departamento y ciudades</th><th className="py-1.5 pr-3">Sector</th>
                    {!directa && <th className="py-1.5 pr-3">FIS</th>}<th className="py-1.5 pr-3">Entidad</th>
                    <th className="py-1.5 pr-3 text-right">Sobres</th>
                  </tr>
                </thead>
                <tbody>
                  {filas.map((f) => (
                    <tr key={clave(f)} className={`border-b border-gray-100 align-top ${f.aviso ? "bg-amber-50" : ""}`}>
                      <td className="py-1.5 pr-3">
                        <input type="checkbox" aria-label={f.fis ? `Llevar la FIS ${f.fis}` : `Llevar el sector ${f.cod_sec} de la orden ${f.orden}`}
                          checked={!quitadas.has(clave(f))} onChange={() => alternar(clave(f))} />
                      </td>
                      <td className="py-1.5 pr-3 font-mono">{f.orden}</td>
                      <td className="py-1.5 pr-3">
                        {f.ciudades ? (
                          <span title={f.ciudades.join(", ")}>
                            <span className="font-medium">{f.departamento}</span>{" "}
                            {f.ciudades.slice(0, 4).join(", ")}
                            {f.ciudades.length > 4 && ` y ${f.ciudades.length - 4} más`}
                          </span>
                        ) : <span className="text-gray-400">leída con la pistola</span>}
                        {f.aviso && <span className="block text-amber-700">{f.aviso}</span>}
                      </td>
                      <td className="py-1.5 pr-3 font-mono">{f.cod_sec}</td>
                      {!directa && <td className="py-1.5 pr-3 font-mono">{f.fis}</td>}
                      <td className="py-1.5 pr-3 text-gray-500">{f.entidad}</td>
                      <td className="py-1.5 pr-3 text-right">{f.sobres.toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <form onSubmit={(e) => { e.preventDefault(); leer(); }} className="flex items-center gap-3 mb-2">
            <input aria-label={directa ? "Sector" : "FIS"} placeholder={directa ? "Agregar un sector: lee una de sus guías" : "Agregar FIS suelta (pistola)"}
              inputMode="numeric" maxLength={directa ? 20 : 10} value={lectura}
              disabled={!codMen || buscar.isPending}
              onChange={(e) => setLectura(e.target.value.replace(/\D/g, ""))} className={`${CAMPO} w-80`} />
            <span className="text-xs text-gray-600">
              {fis.length} {nombreFis} · {sobresFis.toLocaleString()} sobres{consultando > 0 && " · consultando…"}
            </span>
          </form>
          {errorFis && <p role="alert" className="text-sm font-medium text-red-600 mb-2">{errorFis}</p>}
          {directa && (
            <>
              <form onSubmit={(e) => { e.preventDefault(); leerAjuste(); }} className="flex items-center gap-3 mb-2">
                <input aria-label="Guía suelta" placeholder="Agregar una guía suelta (ajuste)" inputMode="numeric" maxLength={20}
                  value={suelta} disabled={!codMen} onChange={(e) => setSuelta(e.target.value.replace(/\D/g, ""))} className={`${CAMPO} w-80`} />
                <span className="text-xs text-gray-600">{ajustes.length.toLocaleString()} {ajustes.length === 1 ? "guía suelta" : "guías sueltas"}</span>
              </form>
              {errorAjuste && <p role="alert" className="text-sm font-medium text-red-600 mb-2">{errorAjuste}</p>}
              {ajustes.length > 0 && (
                <ul className="mb-2 max-h-48 overflow-auto text-xs">
                  {ajustes.map((a) => (
                    <li key={a.serial} className="flex flex-wrap gap-x-3 border-b border-gray-100 py-1">
                      <span className="font-mono">{a.serial}</span><span>Orden {a.orden}</span><span>{a.ciudad}</span>
                      {a.aviso && <span className="text-amber-700">{a.aviso}</span>}
                      <button type="button" className="text-red-600 hover:underline"
                        onClick={() => setAjustes((prev) => prev.filter((x) => x.serial !== a.serial))}>Quitar</button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
          <div className="flex items-center gap-3">
            <button type="button" onClick={confirmar} disabled={!listo || crear.isPending}
              className="px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-50">
              {crear.isPending ? "Creando…" : `Crear planilla (${total.toLocaleString()} sobres)`}
            </button>
            {crear.isError && <span className="text-xs text-red-600">{detalle(crear.error, "No se pudo crear la planilla.")}</span>}
            {!directa && aplicador.data && !aplicador.data.activo && (
              <span className="text-xs text-red-600">El aplicador del SCO está detenido: la planilla quedará en cola.</span>
            )}
          </div>
        </>
      )}

      {envios.data.envios.length > 0 && (
        <div className="mt-4 border-t pt-3 overflow-x-auto">
          <table className="w-full text-xs min-w-[760px]">
            <thead>
              <tr className="text-left text-gray-500 border-b">
                <th className="py-1.5 pr-3">#</th><th className="py-1.5 pr-3">Fecha</th>
                <th className="py-1.5 pr-3">Courier</th><th className="py-1.5 pr-3">Transportadora y guía</th>
                <th className="py-1.5 pr-3">Lote AJ</th><th className="py-1.5 pr-3 text-right">Sobres</th>
                <th className="py-1.5 pr-3">Estado</th><th className="py-1.5 pr-3">Planilla</th>
                <th className="py-1.5 pr-3">Detalle</th>
              </tr>
            </thead>
            <tbody>
              {envios.data.envios.map((e) => (
                <tr key={e.id} className="border-b border-gray-100 align-top">
                  <td className="py-1.5 pr-3 font-mono">{e.id}</td>
                  <td className="py-1.5 pr-3">{new Date(e.creado_en).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</td>
                  <td className="py-1.5 pr-3"><span className="font-mono">{e.cod_men}</span>{e.courier ? ` · ${e.courier}` : ""}</td>
                  <td className="py-1.5 pr-3">{e.transporta} · {e.num_guia}</td>
                  <td className="py-1.5 pr-3 font-mono">{e.lote_aj || "—"}</td>
                  <td className="py-1.5 pr-3 text-right" title={e.sobres_fis != null ? `${e.sobres_fis} de ${e.directo ? "sectores" : "FIS"} y ${e.sobres_aj} de ajuste` : undefined}>
                    {e.sobres_fis != null ? `${(e.sobres_fis + (e.sobres_aj ?? 0)).toLocaleString()} / ` : ""}{e.sobres.toLocaleString()}
                  </td>
                  <td className="py-1.5 pr-3">
                    <span className={`px-2 py-0.5 rounded-full text-[11px] ${ESTADO[e.estado].clase}`}>{ESTADO[e.estado].texto}</span>
                  </td>
                  <td className="py-1.5 pr-3 font-mono font-semibold">{e.planilla ?? "—"}</td>
                  <td className="py-1.5 pr-3 text-gray-500">
                    {e.estado === "en_cola" ? (
                      <button type="button" className="text-red-600 hover:underline"
                        onClick={() => { if (confirm(`¿Anular la planilla #${e.id} antes de que llegue al SCO?`)) anular.mutate(e.id); }}>
                        Anular
                      </button>
                    ) : e.directo && e.estado === "aplicado" ? (
                      <>
                        {e.omitidas ? <span className="mr-2">{e.mensaje}</span> : null}
                        <button type="button" disabled={anular.isPending} className="text-red-600 hover:underline disabled:opacity-50"
                          onClick={() => { if (confirm(`¿Deshacer la planilla ${e.planilla}? Sus guías vuelven a como estaban.`)) anular.mutate(e.id); }}>
                          Deshacer
                        </button>
                      </>
                    ) : (e.estado !== "aplicado" || e.omitidas ? e.mensaje : "")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-[11px] text-gray-400 mt-2">
            {directa ? "La planilla aparece abajo de una vez, para enviarla al courier."
              : "La planilla aparece abajo para enviarla unos 10 minutos después de aplicada."}
          </p>
        </div>
      )}
    </div>
  );
}
