import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { BarChart3, X } from "lucide-react";
import { gestionesApi, type EstadisticaOrden } from "@/api/gestiones";

/**
 * Opción 9 del menú `plan` del SCO ("Estadísticas por Planilla/Mensajero", PLA_EST):
 * por orden, guías, devoluciones, entregas, pendientes y días hábiles hasta la entrega.
 * Sale de operacion.guias; no muestra datos personales.
 */
export function EstadisticasPlanillaSection() {
  const [planilla, setPlanilla] = useState("");
  const [codMen, setCodMen] = useState("");
  const [consulta, setConsulta] = useState<{ planilla: string; codMen: string } | null>(null);

  const { data, isFetching, error } = useQuery({
    queryKey: ["planilla-estadisticas", consulta],
    queryFn: () =>
      gestionesApi
        .estadisticasPlanilla(consulta!.planilla, consulta!.codMen || undefined)
        .then((r) => r.data),
    enabled: !!consulta,
    retry: false,
  });

  function consultar(e: React.FormEvent) {
    e.preventDefault();
    setConsulta({ planilla: planilla.trim(), codMen: codMen.trim() });
  }

  const noExiste =
    (error as { response?: { status?: number } } | null)?.response?.status === 404;

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-4 mb-4">
      <h2 className="text-sm font-semibold text-gray-800 mb-1 flex items-center gap-2">
        <BarChart3 size={16} /> Estadísticas por planilla
      </h2>
      <p className="text-xs text-gray-500 mb-3">
        Opción 9 del menú <span className="font-mono">plan</span>: número de la planilla-lleva y,
        si quieres, el código del mensajero.
      </p>
      <form onSubmit={consultar} className="flex gap-2 mb-3">
        <input
          type="text"
          placeholder="Planilla"
          value={planilla}
          onChange={(e) => setPlanilla(e.target.value)}
          className="w-40 border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
        />
        <input
          type="text"
          placeholder="Mensajero (opcional)"
          maxLength={4}
          value={codMen}
          onChange={(e) => setCodMen(e.target.value)}
          className="w-44 border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
        />
        <button
          type="submit"
          disabled={!planilla.trim()}
          className="px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-50"
        >
          Ver
        </button>
        {consulta && (
          <button
            type="button"
            onClick={() => { setConsulta(null); setPlanilla(""); setCodMen(""); }}
            className="px-3 py-2 text-sm border border-gray-300 rounded-lg text-gray-500 hover:bg-gray-50"
          >
            <X size={14} />
          </button>
        )}
      </form>

      {isFetching && <p className="text-sm text-gray-400">Consultando…</p>}
      {!isFetching && noExiste && (
        <p className="text-sm text-gray-400">
          No hay guías con la planilla <span className="font-mono">{consulta?.planilla}</span>.
        </p>
      )}
      {!isFetching && error && !noExiste && (
        <p className="text-sm text-red-600">Error al consultar la planilla.</p>
      )}

      {data && !isFetching && (
        <>
          <div className="flex flex-wrap gap-4 text-xs text-gray-600 mb-2">
            <span>
              Planilla <span className="font-mono font-semibold">{data.planilla}</span>
              {data.cod_men ? ` · mensajero ${data.cod_men}` : ""}
            </span>
            <span>Mensajeros: {data.mensajeros.join(", ") || "—"}</span>
            {data.excluidas_cajonera > 0 && (
              <span>{data.excluidas_cajonera} en cajonera (no cuentan)</span>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs min-w-[720px]">
              <thead>
                <tr className="text-left text-gray-500 border-b">
                  <th className="py-1.5 pr-3">Orden</th>
                  <th className="py-1.5 pr-3">Emisión</th>
                  <th className="py-1.5 pr-3">Entidad</th>
                  <th className="py-1.5 pr-3 text-right">Guías</th>
                  <th className="py-1.5 pr-3 text-right">Devol.</th>
                  <th className="py-1.5 pr-3 text-right">Entregas</th>
                  <th className="py-1.5 pr-3 text-right">Días háb. (prom.)</th>
                  <th className="py-1.5 pr-3 text-right">Pendientes</th>
                </tr>
              </thead>
              <tbody>
                {data.ordenes.map((o) => (
                  <Fila key={o.orden} o={o} />
                ))}
                <Fila o={data.total} total />
                <tr className="text-gray-500">
                  <td colSpan={4} className="py-1.5 pr-3 text-right">100% =</td>
                  <td className="py-1.5 pr-3 text-right">{data.pct_devolucion.toFixed(2)}%</td>
                  <td className="py-1.5 pr-3 text-right">{data.pct_entrega.toFixed(2)}%</td>
                  <td />
                  <td className="py-1.5 pr-3 text-right">{data.pct_pendiente.toFixed(2)}%</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p className="text-[11px] text-gray-400 mt-2">
            Días hábiles desde la lleva hasta la entrega, sin festivos (
            {data.festivos_fuente === "legacy.fechas" ? "almanaque del SCO" : "calendario de Colombia"}).
            GPS: pendiente de replicar <span className="font-mono">lote_ubi</span>.
          </p>
        </>
      )}
    </div>
  );
}

function Fila({ o, total = false }: { o: EstadisticaOrden; total?: boolean }) {
  const emision = o.f_emi ? o.f_emi.slice(8, 10) + "/" + o.f_emi.slice(5, 7) : "";
  return (
    <tr className={total ? "border-t font-semibold text-gray-900" : "border-b border-gray-100"}>
      <td className="py-1.5 pr-3 font-mono">{total ? "TOTAL" : o.orden}</td>
      <td className="py-1.5 pr-3">{emision}</td>
      <td className="py-1.5 pr-3 truncate max-w-[220px]">{o.no_entidad ?? ""}</td>
      <td className="py-1.5 pr-3 text-right">{o.guias.toLocaleString()}</td>
      <td className="py-1.5 pr-3 text-right">{o.devoluciones.toLocaleString()}</td>
      <td className="py-1.5 pr-3 text-right">{o.entregas.toLocaleString()}</td>
      <td className="py-1.5 pr-3 text-right">{o.dias_entrega_prom ?? "—"}</td>
      <td className="py-1.5 pr-3 text-right">{o.pendientes.toLocaleString()}</td>
    </tr>
  );
}
