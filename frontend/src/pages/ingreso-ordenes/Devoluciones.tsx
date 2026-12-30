import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorDe, ingresoOrdenesApi } from "@/api/ingresoOrdenes";

/** Las guías que la historia sugiere devolver. Ninguna se devuelve sola: la orden se imprime cuando estén decididas. */
export function Devoluciones({ ingreso }: { ingreso: number }) {
  const qc = useQueryClient();
  const [marcadas, setMarcadas] = useState<Set<number>>(new Set());
  const clave = ["ingreso-ordenes-devoluciones", ingreso];
  const { data = [], isError, isLoading } = useQuery({ queryKey: clave, queryFn: () => ingresoOrdenesApi.devoluciones(ingreso) });
  const decidir = useMutation({
    mutationFn: (devolver: boolean) => ingresoOrdenesApi.decidir(ingreso, [...marcadas], devolver),
    onSuccess: () => setMarcadas(new Set()),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: clave });
      qc.invalidateQueries({ queryKey: ["ingreso-ordenes"] });
    },
  });
  const faltan = data.filter((d) => d.devolver === null);
  const todas = data.length > 0 && marcadas.size === data.length;

  function marcar(n: number) {
    const s = new Set(marcadas);
    if (!s.delete(n)) s.add(n);
    setMarcadas(s);
  }

  if (isLoading) return <p className="text-sm text-gray-600">Cargando…</p>;
  if (isError) return <p className="text-sm text-red-700">No se pudieron cargar las devoluciones.</p>;
  return (
    <div className="space-y-2">
      <p className="text-sm text-gray-700">
        Según las dos guías anteriores, estas podrían devolverse. {faltan.length > 0
          ? `Faltan ${faltan.length.toLocaleString("es-CO")} por decidir: hasta entonces la orden no se imprime.` : "Ya están todas decididas."}
      </p>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <button type="button" disabled={!faltan.length} onClick={() => setMarcadas(new Set(faltan.map((d) => d.secuencia)))}
          className="text-primary underline disabled:opacity-50">Marcar las que faltan</button>
        <button type="button" disabled={!marcadas.size || decidir.isPending} onClick={() => decidir.mutate(true)}
          className="rounded border border-red-300 px-3 py-1 text-red-700 disabled:opacity-50">Devolver</button>
        <button type="button" disabled={!marcadas.size || decidir.isPending} onClick={() => decidir.mutate(false)}
          className="rounded border border-primary px-3 py-1 text-primary disabled:opacity-50">Enviar a su sector</button>
        <span className="text-gray-600">{marcadas.size.toLocaleString("es-CO")} marcadas</span>
      </div>
      {decidir.isError && <p role="alert" className="text-sm text-red-700">{errorDe(decidir.error, "No se pudo guardar la decisión")}</p>}
      <div className="max-h-96 overflow-auto rounded border bg-white">
        <table className="min-w-full text-xs">
          <thead className="sticky top-0 bg-gray-50 text-left text-gray-600">
            <tr>
              <th className="px-2 py-1.5"><input type="checkbox" aria-label="Marcar todas" checked={todas}
                onChange={() => setMarcadas(todas ? new Set() : new Set(data.map((d) => d.secuencia)))} /></th>
              {["Guía", "Serial", "Ciudad", "Sector", "Devolución", "Historia", "Decisión"].map((c) => (
                <th key={c} className="whitespace-nowrap px-2 py-1.5 font-medium">{c}</th>))}
            </tr>
          </thead>
          <tbody>
            {data.map((d) => (
              <tr key={d.secuencia} className="border-t">
                <td className="px-2 py-1"><input type="checkbox" aria-label={`Marcar la guía ${d.secuencia}`}
                  checked={marcadas.has(d.secuencia)} onChange={() => marcar(d.secuencia)} /></td>
                <td className="px-2 py-1">{d.secuencia}</td>
                <td className="px-2 py-1 font-mono">{d.serial}</td>
                <td className="px-2 py-1">{d.ciudad}</td>
                <td className="px-2 py-1">{d.sector || "sin sector"}</td>
                <td className="px-2 py-1">{d.propuesta}</td>
                <td className="whitespace-pre px-2 py-1 font-mono">{d.historia}</td>
                <td className="px-2 py-1">{d.devolver === null ? <span className="text-amber-800">por revisar</span>
                  : d.devolver ? "se devuelve" : "se envía"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
