import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, Mail, X } from "lucide-react";
import { seguimientoApi, type Prioridad, type Propuesta, type PropuestaAprobar } from "@/api/seguimiento";
import { ErrorBox, PRIORIDAD, QK, btnPrimario, errorMsg, inputCls, useInvalidar } from "./comunes";
import { RevisionCorreosPanel } from "./RevisionCorreosPanel";

type Edicion = Required<Pick<Propuesta, "titulo" | "fecha_programada" | "prioridad">> & {
  fecha_limite: string; // "" = sin límite
};

function inicial(p: Propuesta): Edicion {
  return { titulo: p.titulo, fecha_programada: p.fecha_programada, fecha_limite: p.fecha_limite ?? "", prioridad: p.prioridad };
}

/** Solo lo que cambió respecto a la propuesta original. */
function cambios(p: Propuesta, e: Edicion): PropuestaAprobar {
  const c: PropuestaAprobar = {};
  if (e.titulo.trim() !== p.titulo) c.titulo = e.titulo.trim();
  if (e.fecha_programada !== p.fecha_programada) c.fecha_programada = e.fecha_programada;
  if ((e.fecha_limite || null) !== p.fecha_limite) c.fecha_limite = e.fecha_limite || null;
  if (e.prioridad !== p.prioridad) c.prioridad = e.prioridad;
  return c;
}

function errorFechas(e: Edicion): string {
  if (!e.titulo.trim()) return "El título no puede quedar vacío";
  if (!e.fecha_programada) return "Falta la fecha programada";
  if (e.fecha_limite && e.fecha_limite < e.fecha_programada) return "El límite es anterior a la fecha programada";
  return "";
}

/** Tareas propuestas por la revisión de correos: se ajustan (fechas, prioridad, título) y se
 *  aprueban o descartan. Aprobar crea la tarea real a nombre de quien aprueba. */
export function PropuestasTab() {
  const invalidar = useInvalidar();
  const [ediciones, setEdiciones] = useState<Record<number, Edicion>>({});
  const [error, setError] = useState("");
  const { data, isLoading } = useQuery({
    queryKey: [QK, "propuestas"],
    queryFn: () => seguimientoApi.propuestas().then((r) => r.data),
  });

  const ed = (p: Propuesta) => ediciones[p.id] ?? inicial(p);
  const editar = <K extends keyof Edicion>(p: Propuesta, campo: K, valor: Edicion[K]) =>
    setEdiciones((prev) => ({ ...prev, [p.id]: { ...ed(p), [campo]: valor } }));

  const aprobar = useMutation({
    mutationFn: (p: Propuesta) => seguimientoApi.aprobarPropuesta(p.id, cambios(p, ed(p))),
    onSuccess: () => {
      setError("");
      invalidar();
    },
    onError: (e) => setError(errorMsg(e, "No se pudo aprobar")),
  });
  const descartar = useMutation({
    mutationFn: (id: number) => seguimientoApi.descartarPropuesta(id),
    onSuccess: invalidar,
    onError: (e) => setError(errorMsg(e, "No se pudo descartar")),
  });
  const aprobarTodas = useMutation({
    mutationFn: async (lista: Propuesta[]) => {
      for (const p of lista) await seguimientoApi.aprobarPropuesta(p.id, cambios(p, ed(p)));
    },
    onSettled: invalidar,
    onError: (e) => setError(errorMsg(e, "Se detuvo al aprobar una de las propuestas")),
  });

  if (isLoading) return <p className="text-sm text-gray-400">Cargando…</p>;
  const pendientes = data?.pendientes ?? [];
  const validas = pendientes.filter((p) => !errorFechas(ed(p)));
  const ocupado = aprobar.isPending || descartar.isPending || aprobarTodas.isPending;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-gray-200 bg-white p-3">
        <div className="flex items-center gap-2 text-sm text-gray-600">
          <Mail size={16} className="text-gray-400" />
          {data?.ultima_recepcion
            ? `Última revisión de correos recibida: ${new Date(data.ultima_recepcion).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" })}`
            : "Todavía no ha llegado ninguna revisión de correos"}
          {!data?.puede_revisar_correos && <span className="text-gray-400">· se envía con el script revisar_correos.py</span>}
        </div>
        {pendientes.length > 1 && (
          <button
            onClick={() => aprobarTodas.mutate(validas)}
            disabled={ocupado || validas.length === 0}
            className={btnPrimario}
          >
            <Check size={16} /> Aprobar {validas.length === pendientes.length ? "todas" : `${validas.length} válidas`}
          </button>
        )}
      </div>
      <ErrorBox msg={error} />
      {data?.puede_revisar_correos && <RevisionCorreosPanel />}

      {!pendientes.length ? (
        <p className="rounded-xl border border-gray-200 bg-white p-6 text-center text-gray-500">No hay propuestas pendientes</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-gray-200 bg-white">
          <table className="min-w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase text-gray-500">
              <tr>
                <th className="px-3 py-2">Prioridad</th>
                <th className="px-3 py-2">Tarea</th>
                <th className="px-3 py-2">Programada</th>
                <th className="px-3 py-2">Límite</th>
                <th className="px-3 py-2"></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {pendientes.map((p) => {
                const e = ed(p);
                const err = errorFechas(e);
                return (
                  <tr key={p.id} className="align-top">
                    <td className="px-3 py-2">
                      <select
                        value={e.prioridad}
                        onChange={(ev) => editar(p, "prioridad", ev.target.value as Prioridad)}
                        className={`rounded px-1.5 py-1 text-xs ${PRIORIDAD[e.prioridad].clases}`}
                      >
                        {(Object.keys(PRIORIDAD) as Prioridad[]).map((k) => (
                          <option key={k} value={k}>{PRIORIDAD[k].label}</option>
                        ))}
                      </select>
                    </td>
                    <td className="min-w-[18rem] px-3 py-2">
                      <input value={e.titulo} onChange={(ev) => editar(p, "titulo", ev.target.value)} className={inputCls} />
                      {p.descripcion && <p className="mt-1 text-xs text-gray-500">{p.descripcion}</p>}
                      {err && <p className="mt-1 text-xs text-red-600">{err}</p>}
                    </td>
                    <td className="px-3 py-2">
                      <input
                        type="date"
                        value={e.fecha_programada}
                        onChange={(ev) => editar(p, "fecha_programada", ev.target.value)}
                        className={`${inputCls} w-36`}
                      />
                    </td>
                    <td className="px-3 py-2">
                      <input
                        type="date"
                        value={e.fecha_limite}
                        min={e.fecha_programada}
                        onChange={(ev) => editar(p, "fecha_limite", ev.target.value)}
                        className={`${inputCls} w-36`}
                      />
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-right">
                      <button
                        onClick={() => aprobar.mutate(p)}
                        disabled={ocupado || !!err}
                        className="mr-3 inline-flex items-center gap-1 text-green-700 hover:text-green-800 disabled:opacity-40"
                        title="Crear la tarea con estos datos"
                      >
                        <Check size={16} /> Aprobar
                      </button>
                      <button
                        onClick={() => descartar.mutate(p.id)}
                        disabled={ocupado}
                        className="inline-flex items-center gap-1 text-gray-500 hover:text-red-600 disabled:opacity-40"
                        title="Descartar la propuesta"
                      >
                        <X size={16} /> Descartar
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
