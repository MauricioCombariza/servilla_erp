import api from "./client";

export interface GrupoCajonera { orden: string; cod_sec: string }
export interface GrupoPendiente extends GrupoCajonera {
  entidad: string;
  por_pasar: number;
  en_cajonera: number;
  /** A la orden le faltan devoluciones por decidir en Ingreso de Órdenes: no pasa. */
  por_revisar: boolean;
}
export interface Paso extends GrupoCajonera { grupo: number; guias: number; entidad: string }
export interface MovimientoCajonera {
  grupo: number;
  creado_en: string;
  usuario: string | null;
  ordenes: string[];
  sectores: string[];
  guias: number;
  deshecho: boolean;
}

export const cajoneraApi = {
  pendientes: (orden: number | null) =>
    api.get<{ modo: "no" | "piloto" | "si"; grupos: GrupoPendiente[] }>("/cajonera", { params: orden ? { orden } : {} }).then((r) => r.data),
  leer: (codigo: string) => api.post<Paso>("/cajonera/leer", { codigo }).then((r) => r.data),
  pasar: (grupos: GrupoCajonera[]) => api.post<Paso>("/cajonera/pasar", { grupos }).then((r) => r.data),
  movimientos: () => api.get<MovimientoCajonera[]>("/cajonera/movimientos").then((r) => r.data),
  deshacer: (grupo: number) =>
    api.post<{ guias: number; omitidas: number }>(`/cajonera/movimientos/${grupo}/deshacer`).then((r) => r.data),
};
