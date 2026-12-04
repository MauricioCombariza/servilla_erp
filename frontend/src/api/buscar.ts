import api from "./client";

export interface PaqueteItem {
  clave: string;
  fuente: "Histórico" | "ERP";
  nombre: string | null;
  direccion: string | null;
  ciudad: string | null;
  fecha: string | null;
  cod_men: string | null;
  estado: string | null;
  cliente: string | null;
  planilla: string | null;
  tipo_gestion: string | null;
  situacion: "Entregado" | "Devuelto" | "Recibido" | null;
  recibido: string | null;
  tula: string | null;
  zona: string | null;
  entregado: string | null;
}

/** "2026-12-03T15:30:00+00:00" → "03/12/2026 10:30" (hora de Bogotá). */
export function fechaHora(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("es-CO", {
    timeZone: "America/Bogota", day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

export interface BuscarResultado {
  total: number;
  historico: number;
  erp: number;
  items: PaqueteItem[];
}

export interface PaqueteLoteItem extends Omit<PaqueteItem, "fuente"> {
  fuente: "Histórico" | "ERP" | "—";
  serial_buscado: string;
  encontrado: boolean;
}

export interface BuscarLoteResultado {
  total: number;
  encontrados: number;
  no_encontrados: number;
  items: PaqueteLoteItem[];
}

export type BuscarModo = "serial" | "lote" | "nombre" | "cedula" | "telefono";

/** Separa un texto pegado (líneas, comas, espacios, tabs) en seriales únicos. */
export function parsearSeriales(texto: string): string[] {
  return [...new Set(texto.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean))];
}

export const buscarApi = {
  buscarPaquete: (q: string, modo: BuscarModo) =>
    api.get<BuscarResultado>("/buscar/paquete", { params: { q, modo } }),

  buscarLote: (seriales: string[]) =>
    api.post<BuscarLoteResultado>("/buscar/paquetes", { seriales }),

  descargarLoteExcel: (seriales: string[]) =>
    api.post("/buscar/paquetes/excel", { seriales }, { responseType: "blob" }),
};
