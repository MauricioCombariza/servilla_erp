import type { Campo, Destino } from "@/api/ingresoOrdenes";

export const CAMPOS: { k: Campo; label: string; obligatorio?: boolean }[] = [
  { k: "nombre", label: "Nombre", obligatorio: true },
  { k: "direccion", label: "Dirección", obligatorio: true },
  { k: "barrio", label: "Barrio" },
  { k: "ciudad", label: "Ciudad", obligatorio: true },
  { k: "departamento", label: "Departamento", obligatorio: true },
  { k: "telefono", label: "Teléfono" },
  { k: "celular", label: "Celular" },
  { k: "tipo_documento", label: "Tipo de documento" },
  { k: "documento", label: "Documento" },
  { k: "referencia", label: "Referencia" },
  { k: "guia_cliente", label: "Guía del cliente" },
  { k: "orden_cliente", label: "Orden del cliente" },
  { k: "producto", label: "Producto" },
  { k: "consecutivo", label: "Consecutivo" },
];

export const DESTINOS: Record<Destino, string> = {
  general: "Cliente general (serial de Servilla)",
  bcs: "Banco Caja Social",
  serial_cliente: "Serial del cliente (Pronticourrier)",
};

export const input = "rounded border px-2 py-1.5 text-sm";
