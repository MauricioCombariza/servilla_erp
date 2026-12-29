import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { PackagePlus, X } from "lucide-react";
import { gestionesApi, type FisCiudad } from "@/api/gestiones";
import { personalApi } from "@/api/personal";
import { useAuthStore } from "@/store/authStore";
import { EN_CURSO, ESTADO } from "./PlanillaLlevaSection";

function detalle(e: unknown, porDefecto: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" ? d : porDefecto;
}

const CAMPO = "border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none";

/** Menú `plan` → 1 → Lotes del SCO: crea la planilla de ciudades de un courier leyendo las FIS. */
export function CrearPlanillaCiudadSection() {
  const { role, pageKeys } = useAuthStore();
  const puede = role === "administrador" || pageKeys.includes("planillas_ciudades_envio");
  const qc = useQueryClient();
  const [codMen, setCodMen] = useState("");
  const [transporta, setTransporta] = useState("");
  const [guia, setGuia] = useState("");
  const [lote, setLote] = useState("");
  const [lectura, setLectura] = useState("");
  const [fis, setFis] = useState<FisCiudad[]>([]);
  const [errorFis, setErrorFis] = useState("");
  const campoFis = useRef<HTMLInputElement>(null);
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
  const encendido = envios.data?.encendido ?? false;
  const aplicador = useQuery({
    queryKey: ["lleva-aplicador"],
    queryFn: () => gestionesApi.aplicadorLleva().then((r) => r.data),
    enabled: puede && encendido,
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
    enabled: puede && encendido && /^[1-9]\d{4,5}$/.test(lote) && !!codMen,
    retry: false,
  });

  // Al terminar una planilla el SCO tarda en mostrarla: se refresca la lista de envío
  const aplicadas = envios.data?.envios.filter((e) => e.estado === "aplicado").length ?? 0;
  useEffect(() => {
    if (aplicadas) qc.invalidateQueries({ queryKey: ["planillas-ciudades"] });
  }, [aplicadas, qc]);

  const crear = useMutation({
    mutationFn: () =>
      gestionesApi.crearEnvioCiudad({
        cod_men: codMen, transporta: transporta.trim(), num_guia: guia.trim(), lote_aj: lote,
        fis: fis.map((f) => f.fis),
      }),
    onSuccess: () => {
      setFis([]);
      leidas.current.clear();
      setGuia("");
      setErrorFis("");
      qc.invalidateQueries({ queryKey: ["ciudad-envios"] });
      qc.invalidateQueries({ queryKey: ["lote-ajuste"] });
    },
  });
  const anular = useMutation({
    mutationFn: (id: number) => gestionesApi.anularEnvioCiudad(id),
    onSettled: () => qc.invalidateQueries({ queryKey: ["ciudad-envios"] }),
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
    leidas.current.add(serial);
    setErrorFis("");
    setConsultando((n) => n + 1);
    cola.current = cola.current.then(async () => {
      try {
        const f = (await gestionesApi.fisCiudad(serial)).data;
        setFis((prev) => [f, ...prev]);
      } catch (e) {
        leidas.current.delete(serial);
        setErrorFis(detalle(e, `No se pudo consultar la FIS ${serial}`));
      } finally {
        setConsultando((n) => n - 1);
      }
    });
  }

  function quitar(serial: string) {
    leidas.current.delete(serial);
    setFis((prev) => prev.filter((f) => f.fis !== serial));
    campoFis.current?.focus();
  }

  const sobresFis = fis.reduce((t, f) => t + f.sobres, 0);
  const total = sobresFis + (ajuste.data?.sobres ?? 0);
  const listo = !!codMen && !!transporta.trim() && !!guia.trim() && !!ajuste.data && total > 0 && !consultando;

  function confirmar() {
    const c = couriers.find((p) => p.codigo === codMen);
    if (confirm(`¿Crear la planilla de ${c?.nombre_completo ?? codMen}?\n\n${fis.length} FIS (${sobresFis} sobres) y ` +
      `${ajuste.data?.sobres ?? 0} sobres del Lote AJ ${lote}.\n${transporta} · guía ${guia}`))
      crear.mutate();
  }

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-4 mb-4">
      <h2 className="text-sm font-semibold text-gray-800 mb-1 flex items-center gap-2">
        <PackagePlus size={16} /> Crear planilla de ciudades
        {aplicador.data && (
          <span className={`ml-auto text-[11px] font-normal px-2 py-0.5 rounded-full ${aplicador.data.activo ? "bg-green-100 text-green-800" : "bg-red-100 text-red-700"}`}>
            Aplicador del SCO: {aplicador.data.activo ? "activo" : "detenido"}
          </span>
        )}
      </h2>
      {encendido && (
        <>
          <p className="text-xs text-gray-500 mb-3">
            Lee las FIS con la pistola. El SCO crea la planilla y le pone el número.
          </p>
          <div className="flex flex-wrap gap-2 mb-2">
            <select aria-label="Courier" value={codMen} onChange={(e) => setCodMen(e.target.value)} className={`${CAMPO} min-w-[220px]`}>
              <option value="">Courier…</option>
              {couriers.map((p) => (
                <option key={p.id} value={p.codigo}>{p.nombre_completo} · {p.codigo}</option>
              ))}
            </select>
            <input aria-label="Transportadora" placeholder="Transportadora" maxLength={10} value={transporta}
              onChange={(e) => setTransporta(e.target.value.toUpperCase())} className={`${CAMPO} w-40`} />
            <input aria-label="Número de guía" placeholder="Número de guía" maxLength={15} value={guia}
              onChange={(e) => setGuia(e.target.value.toUpperCase())} className={`${CAMPO} w-44`} />
            <input aria-label="Lote AJ" placeholder="Lote AJ" inputMode="numeric" maxLength={6} value={lote}
              onChange={(e) => setLote(e.target.value.replace(/\D/g, ""))} className={`${CAMPO} w-28`} />
          </div>
          {ajuste.isError && <p className="text-xs text-red-600 mb-2">{detalle(ajuste.error, "No se pudo consultar el Lote AJ")}</p>}
          {ajuste.data && (
            <p className="text-xs text-gray-600 mb-2">
              Lote AJ {ajuste.data.lote}: {ajuste.data.sobres.toLocaleString()} sobres de este courier.
              {ajuste.data.ya_salieron > 0 && (
                <span className="text-amber-700"> Otros {ajuste.data.ya_salieron.toLocaleString()} ya no están en el lote y no se planillan.</span>
              )}
            </p>
          )}
          <form onSubmit={(e) => { e.preventDefault(); leer(); }} className="flex items-center gap-3 mb-2">
            <input ref={campoFis} aria-label="FIS" placeholder="FIS (pistola)" inputMode="numeric" maxLength={10} value={lectura}
              onChange={(e) => setLectura(e.target.value.replace(/\D/g, ""))} className={`${CAMPO} w-48 font-mono`} />
            <span className="text-xs text-gray-600">
              {fis.length} FIS · {sobresFis.toLocaleString()} sobres{consultando > 0 && " · consultando…"}
            </span>
          </form>
          {errorFis && <p role="alert" className="text-sm font-medium text-red-600 mb-2">{errorFis}</p>}
          {fis.length > 0 && (
            <div className="overflow-auto max-h-72 mb-2">
              <table className="w-full text-xs min-w-[520px]">
                <thead>
                  <tr className="text-left text-gray-500 border-b">
                    <th className="py-1.5 pr-3">FIS</th><th className="py-1.5 pr-3">Sector</th>
                    <th className="py-1.5 pr-3">Orden</th><th className="py-1.5 pr-3">Entidad</th>
                    <th className="py-1.5 pr-3 text-right">Sobres</th><th />
                  </tr>
                </thead>
                <tbody>
                  {fis.map((f) => (
                    <tr key={f.fis} className="border-b border-gray-100">
                      <td className="py-1.5 pr-3 font-mono">{f.fis}</td>
                      <td className="py-1.5 pr-3 font-mono">{f.cod_sec}</td>
                      <td className="py-1.5 pr-3">{f.orden}</td>
                      <td className="py-1.5 pr-3 text-gray-500">{f.entidad}</td>
                      <td className="py-1.5 pr-3 text-right">{f.sobres.toLocaleString()}</td>
                      <td className="py-1.5 text-right">
                        <button type="button" aria-label={`Quitar la FIS ${f.fis}`} onClick={() => quitar(f.fis)}
                          className="text-gray-400 hover:text-red-600"><X size={14} /></button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="flex items-center gap-3">
            <button type="button" onClick={confirmar} disabled={!listo || crear.isPending}
              className="px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-50">
              {crear.isPending ? "Creando…" : `Crear planilla (${total.toLocaleString()} sobres)`}
            </button>
            {crear.isError && <span className="text-xs text-red-600">{detalle(crear.error, "No se pudo crear la planilla.")}</span>}
            {aplicador.data && !aplicador.data.activo && (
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
                  <td className="py-1.5 pr-3 font-mono">{e.lote_aj}</td>
                  <td className="py-1.5 pr-3 text-right" title={e.sobres_fis != null ? `${e.sobres_fis} de FIS y ${e.sobres_aj} de ajuste` : undefined}>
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
                    ) : (e.estado !== "aplicado" || e.omitidas ? e.mensaje : "")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-[11px] text-gray-400 mt-2">
            La planilla aparece abajo para enviarla unos 10 minutos después de aplicada.
          </p>
        </div>
      )}
    </div>
  );
}
