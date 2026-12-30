import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Loader2, Printer } from "lucide-react";
import { errorDe, ingresoOrdenesApi, type FormatoGuia } from "@/api/ingresoOrdenes";
import { input } from "./campos";

const FORMATOS: [FormatoGuia, string][] = [
  ["prueba", "Prueba de entrega (sobres y revistas, 8 por hoja)"],
  ["chica", "Guía chica (revistas, 21 por hoja)"],
];

/** Reemplaza grupos.prg + pila_pro + prueba_2020 / guia_chica_2023: PDF listo para imprimir y cortar. */
export function ImprimirGuias() {
  const [orden, setOrden] = useState("");
  const [formato, setFormato] = useState<FormatoGuia | "">("");
  const buscar = useMutation({ mutationFn: (n: number) => ingresoOrdenesApi.ordenImprimir(n),
    onSuccess: (o) => setFormato(o.formatos.length === 1 ? o.formatos[0] : ""),
  });
  const bajar = useMutation({
    mutationFn: (v: { orden: number; formato: FormatoGuia; parte: number }) => ingresoOrdenesApi.guiasPdf(v.orden, v.formato, v.parte),
    onSuccess: (pdf, v) => {
      const url = URL.createObjectURL(pdf);
      const a = document.createElement("a");
      a.href = url;
      a.download = `guias_${v.orden}_${v.formato}_${v.parte}.pdf`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    },
  });
  const r = buscar.data;
  return (
    <section className="space-y-3 rounded-lg border bg-white p-4">
      <h2 className="font-semibold">Imprimir guías</h2>
      <form className="flex flex-wrap items-end gap-3" onSubmit={(e) => { e.preventDefault(); bajar.reset(); if (Number(orden) > 0) buscar.mutate(Number(orden)); }}>
        <label className="text-xs text-gray-600">Número de orden
          <input className={`${input} block w-32 font-mono`} inputMode="numeric" maxLength={6} value={orden}
            onChange={(e) => { setOrden(e.target.value.replace(/\D/g, "")); buscar.reset(); bajar.reset(); }} />
        </label>
        <button type="submit" disabled={!Number(orden) || buscar.isPending}
          className="flex items-center gap-1.5 rounded border border-primary px-3 py-1.5 text-sm text-primary disabled:opacity-50">
          {buscar.isPending && <Loader2 size={16} className="animate-spin" />} Buscar
        </button>
      </form>
      {buscar.isError && <p className="text-sm text-red-700">{errorDe(buscar.error, "No se pudo buscar la orden")}</p>}
      {r && (
        <>
          <p className="text-sm"><b>{r.orden}</b> · {r.entidad} · {r.servicio} · {r.guias.toLocaleString("es-CO")} guías</p>
          {r.aliadas > 0 && (
            <p className="text-sm text-gray-600">{r.aliadas.toLocaleString("es-CO")} guías más son de PRINDEL o LECTA y no se imprimen.</p>
          )}
          {r.ordenar_por === "sector" && !r.pendiente && (
            <p className="text-sm text-gray-600">Salen ordenadas y numeradas por el sector definitivo, después del arrastre.</p>
          )}
          {r.pendiente && (
            <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              {r.pendiente}. {r.por_revisar > 0 ? "Decídelas arriba, en Últimas órdenes, y busca otra vez."
                : "Espera unos minutos y busca otra vez para imprimirlas en el orden correcto."}
            </p>
          )}
          {r.sin_sector > 0 && (
            <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              {r.sin_sector.toLocaleString("es-CO")} {r.sin_sector === 1 ? "guía va" : "guías van"} sin sector. Puedes ponérselo arriba, en Últimas órdenes, antes de imprimir.
            </p>
          )}
          {r.sin_arrastre > 0 && !r.pendiente && (
            <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              {r.sin_arrastre.toLocaleString("es-CO")} guías todavía no han pasado por arrastre: saldrían sin la dirección y el sector corregidos.
              Si lo acabas de correr, espera unos minutos y busca otra vez.
            </p>
          )}
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs text-gray-600">Formato
              <select className={`${input} block w-96`} value={formato} onChange={(e) => setFormato(e.target.value as FormatoGuia | "")}>
                <option value="">Elige el formato</option>
                {FORMATOS.filter(([k]) => r.formatos.includes(k)).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </label>
            {Array.from({ length: r.partes }, (_, i) => i + 1).map((parte) => (
              <button key={parte} type="button" disabled={!formato || bajar.isPending || !!r.pendiente}
                onClick={() => { if (formato) bajar.mutate({ orden: r.orden, formato, parte }); }}
                className="flex items-center gap-1.5 rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">
                {bajar.isPending && bajar.variables?.parte === parte ? <Loader2 size={16} className="animate-spin" /> : <Printer size={16} />}
                Descargar PDF{r.partes > 1 && ` (${parte} de ${r.partes})`}
              </button>
            ))}
          </div>
          <p className="text-xs text-gray-500">Imprime en carta, por una cara y al 100 % (sin ajustar a la página).</p>
        </>
      )}
      {bajar.isError && <p className="text-sm text-red-700">No se pudo generar el PDF. Intenta otra vez.</p>}
    </section>
  );
}
