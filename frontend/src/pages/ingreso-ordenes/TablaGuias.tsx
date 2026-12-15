import { useState } from "react";
import { Pencil, Trash2 } from "lucide-react";
import type { GuiaRevisada } from "@/api/ingresoOrdenes";
import { CAMPOS, input } from "./campos";

type Filtro = "todas" | "errores" | "avisos";
const POR_PAGINA = 100;

function EditarFila({ guia, sectores, onGuardar, onCerrar }: {
  guia: GuiaRevisada;
  sectores: string[];
  onGuardar: (g: GuiaRevisada) => void;
  onCerrar: () => void;
}) {
  const [datos, setDatos] = useState(guia.datos);
  const [sector, setSector] = useState(guia.sector ?? "");
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <form role="dialog" aria-label={`Fila ${guia.numero}`}
        className="max-h-full w-full max-w-3xl space-y-3 overflow-auto rounded-lg bg-white p-4"
        onSubmit={(e) => { e.preventDefault(); onGuardar({ ...guia, datos, sector: sector.trim() || null }); }}>
        <h2 className="font-semibold">{guia.cod_sec || guia.errores.length ? `Fila ${guia.numero}` : "Destinatario"}</h2>
        {guia.errores.map((x) => <p key={x} className="text-sm text-red-700">{x}</p>)}
        {guia.avisos.map((x) => <p key={x} className="text-sm text-amber-700">{x}</p>)}
        <div className="grid gap-2 sm:grid-cols-2">
          {CAMPOS.map(({ k, label, obligatorio }, i) => (
            <label key={k} className="text-xs text-gray-600">{label}{obligatorio && " *"}
              <input autoFocus={i === 0} className={`${input} block w-full`} value={datos[k] ?? ""} maxLength={300}
                onChange={(e) => setDatos({ ...datos, [k]: e.target.value })} />
            </label>
          ))}
          <label className="text-xs text-gray-600">Sector (vacío: lo calcula el ERP)
            <input className={`${input} block w-full font-mono`} list="sectores-sco" value={sector} maxLength={10}
              placeholder={guia.cod_sec} onChange={(e) => setSector(e.target.value)} />
            <datalist id="sectores-sco">{sectores.map((s) => <option key={s} value={s} />)}</datalist>
          </label>
        </div>
        <div className="flex gap-2">
          <button type="submit" className="rounded bg-primary px-3 py-1.5 text-sm text-white">Guardar</button>
          <button type="button" onClick={onCerrar} className="rounded border px-3 py-1.5 text-sm">Cancelar</button>
        </div>
      </form>
    </div>
  );
}

export function TablaGuias({ guias, sectores, ocupado, editando, setEditando, onGuardar, onQuitar }: {
  guias: GuiaRevisada[];
  sectores: string[];
  ocupado: boolean;
  editando: GuiaRevisada | null;
  setEditando: (g: GuiaRevisada | null) => void;
  onGuardar: (g: GuiaRevisada) => void;
  onQuitar: (numero: number) => void;
}) {
  const [filtro, setFiltro] = useState<Filtro>("todas");
  const [pagina, setPagina] = useState(0);
  const grupos: Record<Filtro, GuiaRevisada[]> = {
    todas: guias,
    errores: guias.filter((g) => g.errores.length > 0),
    avisos: guias.filter((g) => g.avisos.length > 0),
  };
  const visibles = grupos[filtro];
  const paginas = Math.max(1, Math.ceil(visibles.length / POR_PAGINA));
  const p = Math.min(pagina, paginas - 1);
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1 text-sm">
        {([["todas", "Todas"], ["errores", "Con errores"], ["avisos", "Con avisos"]] as const).map(([k, label]) => (
          <button key={k} type="button" onClick={() => { setFiltro(k); setPagina(0); }}
            className={`rounded px-2.5 py-1 ${filtro === k ? "bg-primary text-white" : "border text-gray-600"}`}>
            {label} ({grupos[k].length.toLocaleString("es-CO")})
          </button>
        ))}
        {paginas > 1 && (
          <span className="ml-auto flex items-center gap-2 text-xs text-gray-600">
            <button type="button" disabled={p === 0} onClick={() => setPagina(p - 1)} className="rounded border px-2 py-1 disabled:opacity-40">Anterior</button>
            {p + 1} de {paginas}
            <button type="button" disabled={p + 1 >= paginas} onClick={() => setPagina(p + 1)} className="rounded border px-2 py-1 disabled:opacity-40">Siguiente</button>
          </span>
        )}
      </div>
      <div className="max-h-[55vh] overflow-auto rounded-lg border bg-white">
        <table className="min-w-full text-xs">
          <thead className="sticky top-0 bg-gray-50 text-left text-gray-600">
            <tr>{["Fila", "Nombre", "Dirección", "Ciudad", "Departamento", "Sector", "Valor", "Revisar", ""].map((c) => (
              <th key={c} className="whitespace-nowrap px-2 py-1.5 font-medium">{c}</th>))}</tr>
          </thead>
          <tbody>
            {visibles.slice(p * POR_PAGINA, (p + 1) * POR_PAGINA).map((g) => (
              <tr key={g.numero} className={`border-t ${g.errores.length ? "bg-red-50" : g.avisos.length ? "bg-amber-50" : ""}`}>
                <td className="px-2 py-1">{g.numero}</td>
                <td className="px-2 py-1">{g.datos.nombre}</td>
                <td className="px-2 py-1">{g.datos.direccion}</td>
                <td className="px-2 py-1">{g.datos.ciudad}</td>
                <td className="px-2 py-1">{g.datos.departamento}</td>
                <td className="whitespace-nowrap px-2 py-1 font-mono">{g.cod_sec || "—"}{g.sector && " (a mano)"}</td>
                <td className="whitespace-nowrap px-2 py-1 text-right">{g.valor.toLocaleString("es-CO")}</td>
                <td className="px-2 py-1">
                  {g.errores.map((x) => <div key={x} className="text-red-700">{x}</div>)}
                  {g.avisos.map((x) => <div key={x} className="text-amber-700">{x}</div>)}
                </td>
                <td className="whitespace-nowrap px-2 py-1">
                  <button type="button" disabled={ocupado} aria-label={`Corregir fila ${g.numero}`} onClick={() => setEditando(g)}
                    className="p-1 text-primary disabled:opacity-40"><Pencil size={14} /></button>
                  <button type="button" disabled={ocupado} aria-label={`Quitar fila ${g.numero}`} onClick={() => onQuitar(g.numero)}
                    className="p-1 text-red-700 disabled:opacity-40"><Trash2 size={14} /></button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editando && (
        <EditarFila key={editando.numero} guia={editando} sectores={sectores} onCerrar={() => setEditando(null)}
          onGuardar={onGuardar} />
      )}
    </div>
  );
}
