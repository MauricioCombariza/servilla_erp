import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { errorDe, ingresoOrdenesApi, type Definicion, type Destino, type LayoutCliente } from "@/api/ingresoOrdenes";
import { CAMPOS, DESTINOS, input } from "./campos";

type Tipo = Definicion["tipo"];

function aTexto(v: number | string | [number, number] | undefined): string {
  return Array.isArray(v) ? v.join("-") : v === undefined ? "" : String(v);
}

/** Lo digitado → columna. Ancho fijo: "41-105"; sin encabezado: 5; con encabezado: el nombre. */
function aColumna(texto: string, tipo: Tipo, encabezado: boolean): number | string | [number, number] {
  if (tipo === "ancho_fijo") {
    const m = texto.match(/^(\d+)\s*-\s*(\d+)$/);
    if (!m) throw new Error(`«${texto}» debe ser como 41-105`);
    return [Number(m[1]), Number(m[2])];
  }
  if (encabezado) return texto;
  if (!/^\d+$/.test(texto)) throw new Error(`«${texto}» debe ser el número de la columna`);
  return Number(texto);
}

/** Dónde está cada dato en el archivo de un cliente. Se llena una vez y queda guardado. */
export function LayoutEditor({ inicial, onGuardado, onCerrar }: {
  inicial: LayoutCliente | null;
  onGuardado: (l: LayoutCliente) => void;
  onCerrar: () => void;
}) {
  const d = inicial?.definicion;
  const [nombre, setNombre] = useState(inicial?.nombre ?? "");
  const [destino, setDestino] = useState<Destino>(inicial?.destino ?? "general");
  const [tipo, setTipo] = useState<Tipo>(d?.tipo ?? "excel");
  const [separador, setSeparador] = useState(d?.separador ?? "|");
  const [encabezado, setEncabezado] = useState(d?.encabezado ?? true);
  const [largo, setLargo] = useState(d?.largo ? String(d.largo) : "");
  const [cols, setCols] = useState<Record<string, string>>(
    Object.fromEntries(CAMPOS.map(({ k }) => [k, aTexto(d?.columnas[k])])),
  );

  const guardar = useMutation({
    mutationFn: async () => {
      const columnas: Definicion["columnas"] = {};
      for (const { k } of CAMPOS) {
        const t = cols[k].trim();
        if (t) columnas[k] = aColumna(t, tipo, encabezado);
      }
      return ingresoOrdenesApi.guardarLayout({
        nombre: nombre.trim(), destino,
        definicion: { tipo, columnas, separador, encabezado, largo: tipo === "ancho_fijo" && largo ? Number(largo) : null },
      });
    },
    onSuccess: onGuardado,
  });

  const ayuda = tipo === "ancho_fijo" ? "posiciones, p. ej. 41-105" : encabezado ? "título de la columna" : "número de columna";
  return (
    <form className="space-y-3 rounded-lg border bg-gray-50 p-3"
      onSubmit={(e) => { e.preventDefault(); guardar.mutate(); }}>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs text-gray-600">Nombre del formato
          <input className={`${input} block w-64`} value={nombre} maxLength={80} onChange={(e) => setNombre(e.target.value)} />
        </label>
        <label className="text-xs text-gray-600">Tipo de orden
          <select className={`${input} block`} value={destino} onChange={(e) => setDestino(e.target.value as Destino)}>
            {Object.entries(DESTINOS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <label className="text-xs text-gray-600">Archivo
          <select className={`${input} block`} value={tipo} onChange={(e) => setTipo(e.target.value as Tipo)}>
            <option value="excel">Excel (.xlsx o .xls)</option>
            <option value="delimitado">Texto o CSV con separador</option>
            <option value="ancho_fijo">Texto de ancho fijo</option>
          </select>
        </label>
        {tipo === "delimitado" && (
          <label className="text-xs text-gray-600">Separador
            <select className={`${input} block`} value={separador} onChange={(e) => setSeparador(e.target.value)}>
              <option value="|">|</option><option value=";">;</option><option value=",">,</option>
              <option value={"\t"}>tabulador</option>
            </select>
          </label>
        )}
        {tipo === "ancho_fijo" ? (
          <label className="text-xs text-gray-600">Largo de la línea (opcional)
            <input className={`${input} block w-28`} inputMode="numeric" value={largo}
              onChange={(e) => setLargo(e.target.value.replace(/\D/g, ""))} />
          </label>
        ) : (
          <label className="flex items-center gap-1.5 pb-2 text-sm">
            <input type="checkbox" checked={encabezado} onChange={(e) => setEncabezado(e.target.checked)} />
            La primera fila trae los títulos
          </label>
        )}
      </div>
      <p className="text-xs text-gray-500">Escribe dónde está cada dato ({ayuda}). Deja vacío lo que el archivo no traiga.</p>
      <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
        {CAMPOS.map(({ k, label, obligatorio }) => (
          <label key={k} className="text-xs text-gray-600">{label}{obligatorio && " *"}
            <input className={`${input} block w-full`} value={cols[k]}
              onChange={(e) => setCols({ ...cols, [k]: e.target.value })} />
          </label>
        ))}
      </div>
      {guardar.isError && (
        <p className="text-sm text-red-700">
          {errorDe(guardar.error, guardar.error instanceof Error ? guardar.error.message : "No se pudo guardar")}
        </p>
      )}
      <div className="flex gap-2">
        <button type="submit" disabled={!nombre.trim() || guardar.isPending}
          className="rounded bg-primary px-3 py-1.5 text-sm text-white disabled:opacity-50">Guardar formato</button>
        <button type="button" onClick={onCerrar} className="rounded border px-3 py-1.5 text-sm">Cancelar</button>
      </div>
    </form>
  );
}
