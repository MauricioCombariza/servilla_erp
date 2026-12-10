import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Download, Send, Truck } from "lucide-react";
import { gestionesApi, type EnvioLleva, type VistaPreviaLleva } from "@/api/gestiones";

/** "12, 20 31" → ["12", "20", "31"] */
function lista(texto: string): string[] {
  return texto.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean);
}

async function descargarArchivo(id: number) {
  const r = await gestionesApi.archivoEnvioLleva(id);
  const url = URL.createObjectURL(r.data as Blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `lleva_${id}.txt`;
  a.click();
  URL.revokeObjectURL(url);
}

const ESTADO_CLASE: Record<EnvioLleva["estado"], string> = {
  pendiente: "bg-amber-100 text-amber-800",
  aplicado: "bg-green-100 text-green-800",
  anulado: "bg-gray-100 text-gray-500",
};

/**
 * Opción 4 del menú `plan` del SCO ("Planilla-LLevas Operadores", plan_fis.prg), solo consulta:
 * con el operador y los sectores muestra qué guías de cajonera se llevaría, con los homólogos
 * de sec_uni. La planilla se sigue generando en el SCO.
 */
export function PlanillaLlevaSection() {
  const [codMen, setCodMen] = useState("");
  const [sectores, setSectores] = useState("");
  const [ordenes, setOrdenes] = useState("");
  const [quitados, setQuitados] = useState<Set<string>>(new Set());

  const consulta = useMutation({
    mutationFn: () =>
      gestionesApi
        .vistaPreviaLleva({
          cod_men: codMen.trim(),
          sectores: lista(sectores),
          ordenes: lista(ordenes),
        })
        .then((r) => r.data),
    onSuccess: () => setQuitados(new Set()),
  });
  const data: VistaPreviaLleva | undefined = consulta.data;
  const qc = useQueryClient();
  const envios = useQuery({
    queryKey: ["lleva-envios"],
    queryFn: () => gestionesApi.enviosLleva().then((r) => r.data),
    refetchInterval: 60_000,
  });
  const enviar = useMutation({
    mutationFn: () =>
      gestionesApi
        .crearEnvioLleva({
          cod_men: codMen.trim(),
          sectores: lista(sectores),
          ordenes: lista(ordenes),
          quitar: [...quitados],
        })
        .then((r) => r.data),
    onSuccess: async (env) => {
      await descargarArchivo(env.id);
      qc.invalidateQueries({ queryKey: ["lleva-envios"] });
    },
  });
  const anular = useMutation({
    mutationFn: (id: number) => gestionesApi.anularEnvioLleva(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["lleva-envios"] }),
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
        <Truck size={16} /> Planilla-lleva: vista previa
      </h2>
      <p className="text-xs text-gray-500 mb-3">
        Opción 4 del menú <span className="font-mono">plan</span>. Muestra qué guías de cajonera se
        llevaría el operador con esos sectores (incluye los homólogos de sec_uni). Con{" "}
        <span className="font-mono">ANT</span> trae los sectores guardados del operador, como en el
        SCO. <b>Enviar al SCO</b> descarga el archivo del envío: guárdalo en{" "}
        <span className="font-mono">H:\datos\guias\erp_lleva\</span> y aplícalo en el SCO con{" "}
        <span className="font-mono">plan</span> → "Aplicar planilla del ERP". El SCO pone el número.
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
          placeholder="Sectores: 12, 20 o ANT"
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
          disabled={!codMen.trim() || lista(sectores).length === 0 || consulta.isPending}
          className="px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-50"
        >
          {consulta.isPending ? "Consultando…" : "Ver"}
        </button>
      </form>

      {consulta.isError && (
        <p className="text-sm text-red-600">
          {status?.status === 503 ? status.data?.detail : "Error al consultar la vista previa."}
        </p>
      )}

      {data && (
        <>
          <div className="flex flex-wrap gap-4 text-xs text-gray-600 mb-2">
            <span>
              Operador <span className="font-mono font-semibold">{data.cod_men}</span>
              {data.operador ? ` · ${data.operador}` : " · no está en Personal"}
            </span>
            <span>Sectores: {data.sectores_digitados.join(", ") || "—"}</span>
            {data.sectores_ant.length > 0 && (
              <span>ANT trajo: {data.sectores_ant.join(", ")}</span>
            )}
          </div>
          {(data.descartados.length > 0 || data.sin_homologos.length > 0) && (
            <div className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 mb-2">
              {data.descartados.length > 0 && (
                <p>No numéricos, descartados (como en el SCO): {data.descartados.join(", ")}</p>
              )}
              {data.sin_homologos.length > 0 && (
                <p>
                  Sin homólogos en sec_uni: {data.sin_homologos.join(", ")}. En el SCO estos sectores
                  desaparecen de la planilla sin aviso.
                </p>
              )}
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
                  <Send size={14} /> {enviar.isPending ? "Enviando…" : `Enviar al SCO (${totalLlevar.toLocaleString()} guías)`}
                </button>
                {enviar.data && (
                  <span className="text-xs text-green-700">
                    Envío <b>#{enviar.data.id}</b> creado: guarda <span className="font-mono">lleva_{enviar.data.id}.txt</span> en{" "}
                    <span className="font-mono">H:\datos\guias\erp_lleva\</span> y aplícalo en el SCO.
                  </span>
                )}
                {enviar.isError && <span className="text-xs text-red-600">No se pudo crear el envío.</span>}
              </div>
            </div>
          )}
        </>
      )}

      {(envios.data?.length ?? 0) > 0 && (
        <div className="mt-4 border-t pt-3">
          <h3 className="text-xs font-semibold text-gray-700 mb-2">Envíos al SCO</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-xs min-w-[640px]">
              <thead>
                <tr className="text-left text-gray-500 border-b">
                  <th className="py-1.5 pr-3">#</th>
                  <th className="py-1.5 pr-3">Fecha</th>
                  <th className="py-1.5 pr-3">Operador</th>
                  <th className="py-1.5 pr-3">Sectores</th>
                  <th className="py-1.5 pr-3 text-right">Guías</th>
                  <th className="py-1.5 pr-3">Estado</th>
                  <th className="py-1.5 pr-3">Planilla</th>
                  <th className="py-1.5 pr-3" />
                </tr>
              </thead>
              <tbody>
                {envios.data!.map((e) => (
                  <tr key={e.id} className="border-b border-gray-100">
                    <td className="py-1.5 pr-3 font-mono">{e.id}</td>
                    <td className="py-1.5 pr-3">{new Date(e.creado_en).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</td>
                    <td className="py-1.5 pr-3"><span className="font-mono">{e.cod_men}</span>{e.operador ? ` · ${e.operador}` : ""}</td>
                    <td className="py-1.5 pr-3 text-gray-500">{e.sectores.join(", ")}</td>
                    <td className="py-1.5 pr-3 text-right">
                      {e.estado === "aplicado" ? `${e.aplicadas.toLocaleString()} / ` : ""}{e.guias.toLocaleString()}
                    </td>
                    <td className="py-1.5 pr-3">
                      <span className={`px-2 py-0.5 rounded-full text-[11px] ${ESTADO_CLASE[e.estado]}`}>{e.estado}</span>
                    </td>
                    <td className="py-1.5 pr-3 font-mono">{e.planillas.join(", ") || "—"}</td>
                    <td className="py-1.5 pr-3 whitespace-nowrap">
                      {e.estado === "pendiente" && (
                        <>
                          <button type="button" onClick={() => descargarArchivo(e.id)} className="text-primary hover:underline mr-3 inline-flex items-center gap-1">
                            <Download size={12} /> Archivo
                          </button>
                          <button
                            type="button"
                            onClick={() => { if (confirm(`¿Anular el envío #${e.id}?`)) anular.mutate(e.id); }}
                            className="text-red-600 hover:underline"
                          >
                            Anular
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-[11px] text-gray-400 mt-2">
            "Aplicado" aparece cuando el replicador trae las guías ya en "lleva" con ese operador (unos 10 minutos).
          </p>
        </div>
      )}
    </div>
  );
}
