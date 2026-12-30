import { Fragment, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorDe, ingresoOrdenesApi, type Ingreso } from "@/api/ingresoOrdenes";
import { Devoluciones } from "./Devoluciones";
import { Sectores } from "./Sectores";

const ESTADO: Record<Ingreso["estado"], { texto: string; clase: string }> = {
  en_cola: { texto: "en cola", clase: "bg-gray-100 text-gray-700" },
  en_sco: { texto: "en el SCO", clase: "bg-blue-100 text-blue-800" },
  ingresada: { texto: "ingresada", clase: "bg-green-100 text-green-800" },
  rechazada: { texto: "rechazada", clase: "bg-amber-100 text-amber-800" },
  error: { texto: "error", clase: "bg-red-100 text-red-700" },
  anulada: { texto: "anulada", clase: "bg-gray-100 text-gray-500" },
};

const ARRASTRE: Record<NonNullable<Ingreso["arrastre"]>, { texto: string; clase: string }> = {
  en_cola: { texto: "en cola", clase: "bg-gray-100 text-gray-700" },
  en_sco: { texto: "en el SCO", clase: "bg-blue-100 text-blue-800" },
  hecho: { texto: "hecho", clase: "bg-green-100 text-green-800" },
  error: { texto: "falló", clase: "bg-red-100 text-red-700" },
};

const enCurso = (x: Ingreso) => x.estado === "en_cola" || x.estado === "en_sco"
  || (x.estado === "ingresada" && (x.arrastre === "en_cola" || x.arrastre === "en_sco"));

export function Historial({ sectores }: { sectores: string[] }) {
  const qc = useQueryClient();
  const [abierta, setAbierta] = useState<{ id: number; ver: "devoluciones" | "sectores" } | null>(null);
  const estaAbierta = (id: number, ver: "devoluciones" | "sectores") => abierta?.id === id && abierta.ver === ver;
  const abrir = (id: number, ver: "devoluciones" | "sectores") => setAbierta(estaAbierta(id, ver) ? null : { id, ver });
  const { data = [], isError } = useQuery({
    queryKey: ["ingreso-ordenes"],
    queryFn: ingresoOrdenesApi.historial,
    refetchInterval: (q) => (q.state.data?.some(enCurso) ? 10_000 : 60_000),
  });
  const anular = useMutation({
    mutationFn: (id: number) => ingresoOrdenesApi.anular(id),
    onSettled: () => qc.invalidateQueries({ queryKey: ["ingreso-ordenes"] }),
  });
  const arrastre = useMutation({
    mutationFn: (id: number) => ingresoOrdenesApi.arrastre(id),
    onSettled: () => qc.invalidateQueries({ queryKey: ["ingreso-ordenes"] }),
  });
  return (
    <section className="space-y-2">
      <h2 className="font-semibold">Últimas órdenes</h2>
      {isError && <p className="text-sm text-red-700">No se pudo cargar el historial.</p>}
      {anular.isError && <p className="text-sm text-red-700">{errorDe(anular.error, "No se pudo anular")}</p>}
      {arrastre.isError && <p className="text-sm text-red-700">{errorDe(arrastre.error, "No se pudo pedir el arrastre")}</p>}
      <div className="overflow-auto rounded-lg border bg-white">
        <table className="min-w-full text-xs">
          <thead className="bg-gray-50 text-left text-gray-600">
            <tr>{["Orden", "Cliente", "Servicio", "Guías", "Creada", "Estado", "Seriales", "Respuesta", "Arrastre", ""].map((c) => (
              <th key={c} className="whitespace-nowrap px-2 py-1.5 font-medium">{c}</th>))}</tr>
          </thead>
          <tbody>
            {data.map((x) => (
              <Fragment key={x.id}>
              <tr className="border-t">
                <td className="px-2 py-1 font-semibold">{x.orden}{x.prueba && <span className="font-normal text-amber-700"> · prueba</span>}
                  {x.directa && <span className="font-normal text-gray-500"> · directa</span>}</td>
                <td className="px-2 py-1">{x.entidad}</td>
                <td className="px-2 py-1">{x.servicio}</td>
                <td className="px-2 py-1 text-right">{x.guias.toLocaleString("es-CO")}</td>
                <td className="whitespace-nowrap px-2 py-1">{new Date(x.creado_en).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</td>
                <td className="px-2 py-1"><span className={`whitespace-nowrap rounded-full px-2 py-0.5 ${ESTADO[x.estado].clase}`}>{ESTADO[x.estado].texto}</span></td>
                <td className="whitespace-nowrap px-2 py-1 font-mono">{x.serial_primero && `${x.serial_primero} a ${x.serial_ultimo}`}</td>
                <td className="px-2 py-1">{x.mensaje}</td>
                <td className="px-2 py-1">
                  {x.arrastre && <span className={`whitespace-nowrap rounded-full px-2 py-0.5 ${ARRASTRE[x.arrastre].clase}`}>{ARRASTRE[x.arrastre].texto}</span>}
                  {x.arrastre_mensaje && <span className="ml-1">{x.arrastre_mensaje}</span>}
                  {x.puede_arrastre && (
                    <button type="button" disabled={arrastre.isPending} className="ml-1 whitespace-nowrap text-blue-700 underline disabled:opacity-50"
                      onClick={() => arrastre.mutate(x.id)}>{x.arrastre === "error" ? "Reintentar" : "Correr arrastre"}</button>
                  )}
                  {x.propuestas > 0 && x.estado !== "anulada" && (
                    <button type="button" aria-expanded={estaAbierta(x.id, "devoluciones")} onClick={() => abrir(x.id, "devoluciones")}
                      className={`ml-1 whitespace-nowrap underline ${x.por_revisar > 0 ? "font-semibold text-amber-800" : "text-blue-700"}`}>
                      {x.por_revisar > 0 ? `Revisar ${x.por_revisar.toLocaleString("es-CO")} ${x.por_revisar === 1 ? "devolución" : "devoluciones"}` : "Ver devoluciones"}
                    </button>
                  )}
                  {x.directa && x.estado === "ingresada" && (
                    <button type="button" aria-expanded={estaAbierta(x.id, "sectores")} onClick={() => abrir(x.id, "sectores")}
                      className={`ml-1 whitespace-nowrap underline ${x.sin_sector > 0 ? "font-semibold text-amber-800" : "text-blue-700"}`}>
                      {x.sin_sector > 0 ? `${x.sin_sector.toLocaleString("es-CO")} sin sector` : "Cambiar sector"}
                    </button>
                  )}
                </td>
                <td className="px-2 py-1">
                  {(x.estado === "en_cola" || (x.directa && x.estado === "ingresada")) && (
                    <button type="button" disabled={anular.isPending} className="text-red-700 underline disabled:opacity-50"
                      onClick={() => { if (confirm(`¿Anular la orden ${x.orden}?`)) anular.mutate(x.id); }}>Anular</button>
                  )}
                </td>
              </tr>
              {abierta?.id === x.id && (
                <tr><td colSpan={10} className="bg-gray-50 p-3">
                  {abierta.ver === "devoluciones" ? <Devoluciones ingreso={x.id} /> : <Sectores ingreso={x.id} sectores={sectores} />}
                </td></tr>
              )}
              </Fragment>
            ))}
            {data.length === 0 && !isError && (
              <tr><td colSpan={10} className="px-2 py-3 text-center text-gray-500">Todavía no hay órdenes ingresadas desde el ERP.</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
