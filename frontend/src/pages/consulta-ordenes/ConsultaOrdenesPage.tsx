import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertCircle, Download, Loader2, Search } from "lucide-react";
import { consultaOrdenesApi, type ConsultaOrdenesResultado, type FiltroCliente } from "@/api/consultaOrdenes";

type Pestana = "cliente" | "numero";

// Columnas que se ven en la vista previa (el Excel trae todas)
const VISTA = [
  "orden", "serial", "cliente", "nombred", "dirdes1", "ciudad1", "f_emi", "f_esc", "cod_men",
  "estado", "planilla", "courrier", "tipo_gestion", "fecha_entrega", "horas_ajustadas", "cumple_ans",
];

async function errorDe(e: unknown, def: string): Promise<string> {
  let d = (e as { response?: { data?: unknown } })?.response?.data;
  // Las descargas piden blob: el error del servidor también llega como blob
  if (d instanceof Blob) {
    try { d = JSON.parse(await d.text()); } catch { return def; }
  }
  const detail = (d as { detail?: unknown })?.detail;
  return typeof detail === "string" ? detail : def;
}

function guardar(blob: Blob, nombre: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = nombre;
  a.click();
  URL.revokeObjectURL(url);
}

function Tabla({ data }: { data: ConsultaOrdenesResultado }) {
  if (data.total === 0) return <p className="text-sm text-gray-500">No hay guías para esa consulta.</p>;
  return (
    <div className="space-y-2">
      <p className="text-sm text-gray-600">
        <b>{data.total.toLocaleString("es-CO")}</b> guías
        {data.total > data.filas.length && ` · se muestran las primeras ${data.filas.length}; el Excel trae todas`}
      </p>
      <div className="overflow-auto rounded-lg border bg-white max-h-[60vh]">
        <table className="min-w-full text-xs">
          <thead className="sticky top-0 bg-gray-50">
            <tr>{VISTA.map((c) => <th key={c} className="px-2 py-1.5 text-left font-medium text-gray-600 whitespace-nowrap">{c}</th>)}</tr>
          </thead>
          <tbody>
            {data.filas.map((f, i) => (
              <tr key={`${f.serial}-${i}`} className="border-t">
                {VISTA.map((c) => <td key={c} className="px-2 py-1 whitespace-nowrap">{f[c] ?? ""}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function ConsultaOrdenesPage() {
  const [pestana, setPestana] = useState<Pestana>("cliente");
  const [filtro, setFiltro] = useState({ desde: "", hasta: "", cliente: "" });
  const [ordenes, setOrdenes] = useState("");
  const [error, setError] = useState("");
  const [descargando, setDescargando] = useState(false);

  const filtroCliente = (): FiltroCliente => ({
    orden_desde: Number(filtro.desde), orden_hasta: Number(filtro.hasta), cliente: filtro.cliente.trim(),
  });
  const valido = pestana === "cliente"
    ? /^\d+$/.test(filtro.desde) && /^\d+$/.test(filtro.hasta)
    : ordenes.trim().length > 0;

  const consulta = useMutation({
    mutationFn: () => (pestana === "cliente"
      ? consultaOrdenesApi.porCliente(filtroCliente())
      : consultaOrdenesApi.porNumero(ordenes)).then((r) => r.data),
    onMutate: () => setError(""),
    onError: async (e) => setError(await errorDe(e, "No se pudo hacer la consulta")),
  });

  async function descargar() {
    setDescargando(true);
    setError("");
    try {
      if (pestana === "cliente") {
        const f = filtroCliente();
        const r = await consultaOrdenesApi.porClienteExcel(f);
        guardar(r.data as Blob, `ordenes_por_cliente_${f.orden_desde}_${f.orden_hasta}.xlsx`);
      } else {
        const r = await consultaOrdenesApi.porNumeroExcel(ordenes);
        guardar(r.data as Blob, "ordenes_por_numero.xlsx");
      }
    } catch (e) {
      setError(await errorDe(e, "Error al generar el archivo"));
    } finally {
      setDescargando(false);
    }
  }

  function cambiar(p: Pestana) {
    setPestana(p);
    consulta.reset();
    setError("");
  }

  const input = "rounded border px-2 py-1.5 text-sm";
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Consulta de Órdenes</h1>
        <p className="text-sm text-gray-500">
          Guías de las órdenes con los ajustes del dashboard (cliente, estado, planilla), lo que sabe el ERP
          (gestión, fecha de entrega) y el tiempo de entrega ajustado.
        </p>
      </div>

      <div className="flex gap-1 border-b">
        {([["cliente", "Por cliente"], ["numero", "Por número"]] as const).map(([k, label]) => (
          <button key={k} onClick={() => cambiar(k)}
            className={`px-3 py-1.5 text-sm ${pestana === k ? "border-b-2 border-primary font-medium text-primary" : "text-gray-500"}`}>
            {label}
          </button>
        ))}
      </div>

      <form
        className="flex flex-wrap items-end gap-3 rounded-lg border bg-white px-4 py-3"
        onSubmit={(e) => { e.preventDefault(); if (valido) consulta.mutate(); }}
      >
        {pestana === "cliente" ? (
          <>
            <label className="text-xs text-gray-600">Orden inicial
              <input className={`${input} block w-32`} inputMode="numeric" value={filtro.desde}
                onChange={(e) => setFiltro({ ...filtro, desde: e.target.value.trim() })} />
            </label>
            <label className="text-xs text-gray-600">Orden final
              <input className={`${input} block w-32`} inputMode="numeric" value={filtro.hasta}
                onChange={(e) => setFiltro({ ...filtro, hasta: e.target.value.trim() })} />
            </label>
            <label className="text-xs text-gray-600">Cliente (contiene; vacío = todos)
              <input className={`${input} block w-64`} value={filtro.cliente} placeholder="p. ej. carvajal"
                onChange={(e) => setFiltro({ ...filtro, cliente: e.target.value })} />
            </label>
          </>
        ) : (
          <label className="text-xs text-gray-600 flex-1 min-w-[18rem]">Órdenes (separadas por coma, espacio o salto de línea)
            <textarea className={`${input} block w-full h-24 font-mono`} value={ordenes}
              placeholder="123901, 123902, 123950" onChange={(e) => setOrdenes(e.target.value)} />
          </label>
        )}
        <button type="submit" disabled={!valido || consulta.isPending}
          className="flex items-center gap-1.5 rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">
          {consulta.isPending ? <Loader2 size={16} className="animate-spin" /> : <Search size={16} />} Consultar
        </button>
        <button type="button" onClick={descargar} disabled={!valido || descargando}
          className="flex items-center gap-1.5 rounded border border-primary px-3 py-1.5 text-sm text-primary disabled:opacity-50">
          <Download size={16} /> {descargando ? "Generando…" : "Excel"}
        </button>
      </form>

      {error && (
        <p className="flex items-center gap-2 text-sm text-red-700"><AlertCircle size={16} /> {error}</p>
      )}
      {consulta.data && <Tabla data={consulta.data} />}
    </div>
  );
}
