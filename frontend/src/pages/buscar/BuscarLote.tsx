import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Download, Search } from "lucide-react";
import { buscarApi, fechaHora, parsearSeriales, type BuscarLoteResultado } from "@/api/buscar";
import { SituacionBadge } from "./BuscarPaquetePage";

const MAX_SERIALES = 1000;

export function BuscarLote() {
  const [texto, setTexto] = useState("");
  const [buscados, setBuscados] = useState<string[]>([]);
  const [descargando, setDescargando] = useState(false);
  const seriales = parsearSeriales(texto);
  const excede = seriales.length > MAX_SERIALES;

  const busqueda = useMutation<BuscarLoteResultado, Error, string[]>({
    mutationFn: (lista) => buscarApi.buscarLote(lista).then((r) => r.data),
  });

  function handleBuscar(e: React.FormEvent) {
    e.preventDefault();
    if (seriales.length === 0 || excede) return;
    setBuscados(seriales);
    busqueda.mutate(seriales);
  }

  async function handleExcel() {
    if (buscados.length === 0) return;
    setDescargando(true);
    try {
      const r = await buscarApi.descargarLoteExcel(buscados);
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "gestion_seriales.xlsx";
      a.click();
      URL.revokeObjectURL(url);
    } finally {
      setDescargando(false);
    }
  }

  const data = busqueda.data;

  return (
    <div>
      <form onSubmit={handleBuscar} className="mb-6">
        <textarea
          value={texto}
          onChange={(e) => setTexto(e.target.value)}
          rows={8}
          placeholder={"Pega los seriales, uno por línea (también sirven comas, espacios o una columna copiada de Excel)"}
          className="w-full max-w-2xl p-3 border border-gray-300 rounded-lg text-sm font-mono focus:ring-2 focus:ring-primary outline-none"
        />
        <div className="flex items-center gap-3 mt-2">
          <button
            type="submit"
            disabled={seriales.length === 0 || excede || busqueda.isPending}
            className="inline-flex items-center gap-1.5 px-4 py-2 bg-primary text-white text-sm font-medium rounded-lg disabled:opacity-50 hover:bg-primary/90 transition-colors"
          >
            <Search size={14} /> Buscar {seriales.length > 0 && `(${seriales.length})`}
          </button>
          {excede && (
            <span className="text-sm text-red-600">Máximo {MAX_SERIALES} seriales por búsqueda.</span>
          )}
        </div>
      </form>

      {busqueda.isPending && <p className="text-sm text-gray-500 mb-4">Buscando...</p>}
      {busqueda.isError && (
        <p className="text-sm text-red-600 mb-4">Error al buscar. Intenta de nuevo.</p>
      )}

      {data && !busqueda.isPending && (
        <>
          <div className="flex items-center justify-between mb-4">
            <p className="text-sm text-gray-600">
              <span className="font-medium">{data.total}</span> serial(es) — Encontrados:{" "}
              <span className="font-medium text-green-700">{data.encontrados}</span> · No encontrados:{" "}
              <span className="font-medium text-red-600">{data.no_encontrados}</span>
            </p>
            <button
              onClick={handleExcel}
              disabled={descargando}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 border border-gray-300 text-sm rounded-lg hover:bg-gray-50 disabled:opacity-50"
            >
              <Download size={14} /> {descargando ? "Generando..." : "Descargar Excel"}
            </button>
          </div>

          <div className="bg-white border border-gray-200 rounded-xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-gray-50 border-b border-gray-200">
                    {["Serial", "Situación", "Recibido", "Entregado", "Estado", "Tipo gestión", "Mensajero", "Planilla", "Cliente", "Fecha", "Fuente"].map((h) => (
                      <th key={h} className="text-left px-4 py-3 font-medium text-gray-600">{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100">
                  {data.items.map((item) => (
                    <tr
                      key={item.serial_buscado}
                      className={item.encontrado ? "hover:bg-gray-50" : "bg-red-50"}
                    >
                      <td className="px-4 py-2 font-mono text-xs text-gray-800">{item.serial_buscado}</td>
                      {item.encontrado ? (
                        <>
                          <td className="px-4 py-2"><SituacionBadge situacion={item.situacion} /></td>
                          <td className="px-4 py-2 text-xs text-gray-500">{item.recibido ? `${fechaHora(item.recibido)} · ${item.tula}` : "—"}</td>
                          <td className="px-4 py-2 text-xs text-gray-500">{item.entregado ? fechaHora(item.entregado) : "—"}</td>
                          <td className="px-4 py-2 text-gray-700">{item.estado ?? "—"}</td>
                          <td className="px-4 py-2 text-gray-700">{item.tipo_gestion ?? "—"}</td>
                          <td className="px-4 py-2 text-gray-600">{item.cod_men ?? "—"}</td>
                          <td className="px-4 py-2 font-mono text-xs text-gray-600">{item.planilla ?? "—"}</td>
                          <td className="px-4 py-2 text-gray-600">{item.cliente ?? "—"}</td>
                          <td className="px-4 py-2 text-gray-500">{item.fecha ?? "—"}</td>
                          <td className="px-4 py-2 text-xs text-gray-600">{item.fuente}</td>
                        </>
                      ) : (
                        <td colSpan={10} className="px-4 py-2 text-red-600 text-xs">No encontrado: no se ha leído en tulas, ni tiene gestión, ni está en el histórico</td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
