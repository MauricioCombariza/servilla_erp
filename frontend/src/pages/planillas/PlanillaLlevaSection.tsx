import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Send, Truck } from "lucide-react";
import { gestionesApi, type EnvioLleva, type VistaPreviaLleva } from "@/api/gestiones";

/** "12, 20 31" → ["12", "20", "31"] */
function lista(texto: string): string[] {
  return texto.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean);
}

export const ESTADO: Record<EnvioLleva["estado"], { texto: string; clase: string }> = {
  en_cola: { texto: "en cola", clase: "bg-gray-100 text-gray-700" },
  en_sco: { texto: "en el SCO", clase: "bg-blue-100 text-blue-800" },
  aplicado: { texto: "aplicada", clase: "bg-green-100 text-green-800" },
  rechazado: { texto: "rechazada", clase: "bg-amber-100 text-amber-800" },
  error: { texto: "error", clase: "bg-red-100 text-red-700" },
  anulado: { texto: "anulada", clase: "bg-gray-100 text-gray-400" },
};

export const EN_CURSO: EnvioLleva["estado"][] = ["en_cola", "en_sco"];

/**
 * Opción 4 del menú `plan` del SCO ("Planilla-LLevas Operadores", plan_fis.prg), solo consulta:
 * con el operador y los sectores muestra qué guías de cajonera se llevaría, con los homólogos
 * de sec_uni. La planilla la escribe el SCO o, con ESCRITURA_DIRECTA, el ERP.
 */
export function PlanillaLlevaSection() {
  const [codMen, setCodMen] = useState("");
  const [sectores, setSectores] = useState("");
  const [ordenes, setOrdenes] = useState("");
  const [piloto, setPiloto] = useState(false);
  const [quitados, setQuitados] = useState<Set<string>>(new Set());

  const aplicador = useQuery({
    queryKey: ["lleva-aplicador"],
    queryFn: () => gestionesApi.aplicadorLleva().then((r) => r.data),
    refetchInterval: 30_000,
  });
  const modo = aplicador.data?.directa ?? "no";
  const pedirDirecta = modo === "piloto" && piloto;
  const directa = modo === "si" || pedirDirecta;

  const consulta = useMutation({
    mutationFn: () =>
      gestionesApi
        .vistaPreviaLleva({
          cod_men: codMen.trim(),
          sectores: [sectores],
          ordenes: lista(ordenes),
          directa: pedirDirecta,
        })
        .then((r) => r.data),
    onSuccess: () => setQuitados(new Set()),
  });
  const data: VistaPreviaLleva | undefined = consulta.data;
  const qc = useQueryClient();
  const envios = useQuery({
    queryKey: ["lleva-envios"],
    queryFn: () => gestionesApi.enviosLleva().then((r) => r.data),
    // mientras haya planillas en camino se refresca seguido
    refetchInterval: (q) => (q.state.data?.some((e) => EN_CURSO.includes(e.estado)) ? 10_000 : 60_000),
  });
  const enviar = useMutation({
    mutationFn: () =>
      gestionesApi
        .crearEnvioLleva({
          cod_men: codMen.trim(),
          sectores: [sectores],
          ordenes: lista(ordenes),
          quitar: [...quitados],
          directa: pedirDirecta,
        })
        .then((r) => r.data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["lleva-envios"] });
      consulta.reset();
      setQuitados(new Set());
    },
  });
  const anular = useMutation({
    mutationFn: (id: number) => gestionesApi.anularEnvioLleva(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["lleva-envios"] }),
    onError: (e: { response?: { data?: { detail?: string } } }) =>
      alert(e.response?.data?.detail ?? "No se pudo anular"),
  });

  const totalLlevar = useMemo(
    () => (data?.sectores ?? []).filter((s) => !quitados.has(s.cod_sec)).reduce((t, s) => t + s.guias, 0),
    [data, quitados],
  );

  function alternar(cod: string) {
    setQuitados((prev) => {
      const n = new Set(prev);
      if (n.has(cod)) n.delete(cod); else n.add(cod);
      return n;
    });
  }

  const status = (consulta.error as { response?: { status?: number; data?: { detail?: string } } } | null)?.response;

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-4 mb-4">
      <h2 className="text-sm font-semibold text-gray-800 mb-1 flex items-center gap-2">
        <Truck size={16} /> Planilla-lleva
        {aplicador.data && modo !== "si" && (
          <span
            className={`ml-auto text-[11px] font-normal px-2 py-0.5 rounded-full ${aplicador.data.activo ? "bg-green-100 text-green-800" : "bg-red-100 text-red-700"}`}
            title={aplicador.data.valor ? `Último latido del SCO: ${aplicador.data.valor}` : "Sin latido"}
          >
            Aplicador del SCO: {aplicador.data.activo ? "activo" : "detenido"}
          </span>
        )}
      </h2>
      <p className="text-xs text-gray-500 mb-3">
        Opción 4 del menú <span className="font-mono">plan</span>. Muestra las guías de cajonera que se
        llevaría el operador con esos sectores (incluye los homólogos de sec_uni; con{" "}
        <span className="font-mono">ANT</span> trae sus sectores guardados). <span className="font-mono">103-107</span>{" "}
        abre el rango; los sectores con letras van con su nombre (<span className="font-mono">V15</span> trae
        todos sus subsectores, <span className="font-mono">V15, 12</span> solo ese; <span className="font-mono">_SANTAN</span>).
        Si un sector de Bogotá va seguido de un número, ese número se toma como su subsector: sepárelos con{" "}
        <span className="font-mono">;</span>. {directa
          ? <><b>Crear planilla</b> la deja lista de una vez, con su número.</>
          : <><b>Crear planilla</b> la manda al SCO, que la aplica como la opción 4 y le pone el número; en uno o dos minutos aparece abajo.</>}
      </p>
      <form
        onSubmit={(e) => { e.preventDefault(); consulta.mutate(); }}
        className="flex flex-wrap gap-2 mb-3"
      >
        <input
          type="text"
          placeholder="Operador (cod_men)"
          maxLength={4}
          value={codMen}
          onChange={(e) => setCodMen(e.target.value)}
          className="w-40 border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
        />
        <input
          type="text"
          placeholder="Sectores: 12, 103-107, V15, 12; A 1, 2; _SANTAN o ANT"
          value={sectores}
          onChange={(e) => setSectores(e.target.value)}
          className="flex-1 min-w-[200px] border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
        />
        <input
          type="text"
          placeholder="Órdenes (opcional)"
          value={ordenes}
          onChange={(e) => setOrdenes(e.target.value)}
          className="w-48 border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
        />
        <button
          type="submit"
          disabled={!codMen.trim() || !sectores.trim() || consulta.isPending}
          className="px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-50"
        >
          {consulta.isPending ? "Consultando…" : "Ver"}
        </button>
      </form>

      {modo === "piloto" && (
        <label className="flex items-center gap-2 text-sm mb-3">
          <input type="checkbox" checked={piloto} disabled={enviar.isPending || consulta.isPending}
            onChange={(e) => { setPiloto(e.target.checked); consulta.reset(); }} />
          Planilla directa en el ERP (piloto): solo las órdenes ingresadas directo
        </label>
      )}

      {consulta.isError && (
        <p className="text-sm text-red-600">
          {status?.status === 503 || status?.status === 409 ? status.data?.detail : "Error al consultar la vista previa."}
        </p>
      )}

      {data && (
        <>
          <div className="flex flex-wrap gap-4 text-xs text-gray-600 mb-2">
            <span>
              Operador <span className="font-mono font-semibold">{data.cod_men}</span>
              {data.operador ? ` · ${data.operador}` : " · no está en Personal"}
            </span>
            <span>Sectores: {data.sectores_digitados.join(" · ") || "—"}</span>
            {data.sectores_ant.length > 0 && (
              <span>ANT trajo: {data.sectores_ant.join(" · ")}</span>
            )}
          </div>
          {data.otras_guias > 0 && (
            <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mb-2">
              En estos sectores hay otras {data.otras_guias.toLocaleString()} guías {directa ? "del SCO" : "ingresadas directo en el ERP"}: van
              en otra planilla.
            </p>
          )}
          {(data.descartados.length > 0 || data.sin_homologos.length > 0) && (
            <div className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mb-2">
              {data.descartados.length > 0 && (
                <p>No reconocidos (sin guías en cajonera con ese sector): {data.descartados.join(" · ")}</p>
              )}
              {data.sin_homologos.length > 0 && (
                <p>
                  Sin homólogos en sec_uni: {data.sin_homologos.join(", ")}. En el SCO estos sectores
                  desaparecen de la planilla sin aviso.
                </p>
              )}
            </div>
          )}
          {data.detalle_sectores.length > 0 && (
            <div className="grid gap-2 sm:grid-cols-2 mb-3">
              {data.detalle_sectores.map((d) => (
                <div key={d.sector} className="border border-gray-200 rounded-lg px-3 py-2 text-xs">
                  <div className="font-semibold text-gray-800">
                    Sector <span className="font-mono">{d.sector}</span>
                    {d.alias && <span className="font-normal text-gray-500"> · {d.alias}</span>}
                    {d.localidad && <span className="font-normal text-gray-500"> · {d.localidad}</span>}
                    <span className="float-right font-normal">
                      {d.guias_cajonera.toLocaleString()} en cajonera
                    </span>
                  </div>
                  {d.homologos.length > 0 ? (
                    <ul className="mt-1 text-gray-600">
                      {d.homologos.map((h) => (
                        <li key={h.cod_sec}>
                          <span className="font-mono">{h.cod_sec}</span>
                          {h.definicion && <span className="text-gray-400"> — {h.definicion}</span>}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mt-1 text-amber-700">Sin homólogos en sec_uni.</p>
                  )}
                  {d.guias_cajonera === 0 && d.guias_j_escaneadas > 0 && (
                    <p className="mt-1 text-amber-700">
                      Hay {d.guias_j_escaneadas.toLocaleString()} guías de este sector en cajonera (j), pero ya
                      tienen escáner (entrega o devolución): no se llevan, igual que en el SCO.
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
          {data.sectores.length === 0 ? (
            <p className="text-sm text-gray-400">No hay guías en cajonera para esos sectores.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs min-w-[560px]">
                <thead>
                  <tr className="text-left text-gray-500 border-b">
                    <th className="py-1.5 pr-3">Llevar</th>
                    <th className="py-1.5 pr-3">Sector</th>
                    <th className="py-1.5 pr-3">Digitado</th>
                    <th className="py-1.5 pr-3 text-right">Guías</th>
                    <th className="py-1.5 pr-3">Órdenes</th>
                  </tr>
                </thead>
                <tbody>
                  {data.sectores.map((s) => (
                    <tr key={s.cod_sec} className="border-b border-gray-100">
                      <td className="py-1.5 pr-3">
                        <input
                          type="checkbox"
                          checked={!quitados.has(s.cod_sec)}
                          onChange={() => alternar(s.cod_sec)}
                        />
                      </td>
                      <td className="py-1.5 pr-3 font-mono">{s.cod_sec}</td>
                      <td className="py-1.5 pr-3 font-mono text-gray-500">{s.sector_digitado}</td>
                      <td className="py-1.5 pr-3 text-right">{s.guias.toLocaleString()}</td>
                      <td className="py-1.5 pr-3 text-gray-500">{s.ordenes.join(", ")}</td>
                    </tr>
                  ))}
                  <tr className="border-t font-semibold text-gray-900">
                    <td colSpan={3} className="py-1.5 pr-3 text-right">Total a llevar</td>
                    <td className="py-1.5 pr-3 text-right">{totalLlevar.toLocaleString()}</td>
                    <td className="py-1.5 pr-3 text-gray-400 font-normal">
                      de {data.total_guias.toLocaleString()} en cajonera
                    </td>
                  </tr>
                </tbody>
              </table>
              <div className="flex items-center gap-3 mt-3">
                <button
                  type="button"
                  onClick={() => enviar.mutate()}
                  disabled={totalLlevar === 0 || enviar.isPending}
                  className="flex items-center gap-1.5 px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-50"
                >
                  <Send size={14} /> {enviar.isPending ? "Creando…" : `Crear planilla (${totalLlevar.toLocaleString()} guías)`}
                </button>
                {aplicador.data && !directa && !aplicador.data.activo && (
                  <span className="text-xs text-red-600">
                    El aplicador del SCO está detenido: la planilla quedará en cola hasta que arranque.
                  </span>
                )}
                {enviar.isError && (
                  <span className="text-xs text-red-600">
                    {(enviar.error as { response?: { data?: { detail?: string } } }).response?.data?.detail ??
                      "No se pudo crear la planilla."}
                  </span>
                )}
              </div>
            </div>
          )}
        </>
      )}

      {(envios.data?.length ?? 0) > 0 && (
        <div className="mt-4 border-t pt-3">
          <h3 className="text-xs font-semibold text-gray-700 mb-2">Planillas creadas desde el ERP</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-xs min-w-[720px]">
              <thead>
                <tr className="text-left text-gray-500 border-b">
                  <th className="py-1.5 pr-3">#</th>
                  <th className="py-1.5 pr-3">Fecha</th>
                  <th className="py-1.5 pr-3">Operador</th>
                  <th className="py-1.5 pr-3">Sectores</th>
                  <th className="py-1.5 pr-3 text-right">Guías</th>
                  <th className="py-1.5 pr-3">Estado</th>
                  <th className="py-1.5 pr-3">Planilla</th>
                  <th className="py-1.5 pr-3">Detalle</th>
                </tr>
              </thead>
              <tbody>
                {envios.data!.map((e) => (
                  <tr key={e.id} className="border-b border-gray-100 align-top">
                    <td className="py-1.5 pr-3 font-mono">{e.id}</td>
                    <td className="py-1.5 pr-3">{new Date(e.creado_en).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</td>
                    <td className="py-1.5 pr-3"><span className="font-mono">{e.cod_men}</span>{e.operador ? ` · ${e.operador}` : ""}</td>
                    <td className="py-1.5 pr-3 text-gray-500">{e.sectores.join(" · ")}</td>
                    <td className="py-1.5 pr-3 text-right">
                      {e.aplicadas != null ? `${e.aplicadas.toLocaleString()} / ` : ""}{e.guias.toLocaleString()}
                    </td>
                    <td className="py-1.5 pr-3">
                      <span className={`px-2 py-0.5 rounded-full text-[11px] ${ESTADO[e.estado].clase}`}>{ESTADO[e.estado].texto}</span>
                    </td>
                    <td className="py-1.5 pr-3 font-mono font-semibold">{e.planilla ?? "—"}</td>
                    <td className="py-1.5 pr-3 text-gray-500">
                      {e.estado === "en_cola" ? (
                        <button
                          type="button"
                          onClick={() => { if (confirm(`¿Anular la planilla #${e.id} antes de que llegue al SCO?`)) anular.mutate(e.id); }}
                          className="text-red-600 hover:underline"
                        >
                          Anular
                        </button>
                      ) : (
                        <>
                          {e.directo && e.estado === "aplicado" && (
                            <button
                              type="button"
                              disabled={anular.isPending}
                              onClick={() => { if (confirm(`¿Deshacer la planilla ${e.planilla}? Sus guías vuelven a cajonera.`)) anular.mutate(e.id); }}
                              className="mr-2 text-red-600 hover:underline disabled:opacity-50"
                            >
                              Deshacer
                            </button>
                          )}
                          {e.omitidas ? `${e.omitidas} omitidas (ya no estaban en cajonera). ` : ""}
                          {e.estado !== "aplicado" ? e.mensaje : ""}
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {modo !== "si" && <p className="text-[11px] text-gray-400 mt-2">
            En cola → el replicador la sube al SCO (unos 30 s) → el SCO la aplica y le pone el número (unos 20 s).
            Las guías que alguien movió mientras tanto se omiten.
          </p>}
        </div>
      )}
    </div>
  );
}
