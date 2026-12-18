import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { AlertTriangle, ArrowRight, CheckCircle2, Download, FileSpreadsheet, Loader2, Upload } from "lucide-react";
import {
  esTarea,
  paquetesDespachoApi,
  type CargaDespachoResult,
  type ColumnasFaltantes,
  type PaqueteSinSector,
  type TareaCargaDespacho,
} from "@/api/paquetesDespacho";
import { FlujoPaquetesNav } from "./FlujoPaquetesNav";
import { CerrarSesionBoton } from "./CerrarSesionBoton";

/** Fecha de hoy en Bogotá (YYYY-MM-DD), aunque el celular tenga otra zona horaria. */
function hoyBogota(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Bogota" }).format(new Date());
}

type ErrorCarga = { mensaje: string; faltantes?: string[]; columnasArchivo?: string[] };

// Con señal mala la subida se corta: se reintenta sola (la carga reemplaza por serial,
// así que mandar el mismo archivo otra vez deja la base igual)
const INTENTOS_SUBIDA = 4;
const ESPERA_SUBIDA_MS = 120_000;

const esperar = (ms: number) => new Promise((r) => setTimeout(r, ms));

// Base que solo trae "Waybill No.": se completa con iMile en el servidor y aquí se pregunta
// el estado. El id se guarda para seguir mostrando el avance si se recarga la página.
const CLAVE_TAREA = "subirDespacho.tareaImile";
const CONSULTA_ESTADO_MS = 3000;

function leerTareaGuardada(): string | null {
  try {
    return localStorage.getItem(CLAVE_TAREA);
  } catch {
    return null;
  }
}

function guardarTarea(id: string | null) {
  try {
    if (id) localStorage.setItem(CLAVE_TAREA, id);
    else localStorage.removeItem(CLAVE_TAREA);
  } catch {
    // sin localStorage (modo privado): solo no se retoma al recargar
  }
}

function esNoEncontrada(e: unknown): boolean {
  return (e as { response?: { status?: number } })?.response?.status === 404;
}

function sinRespuesta(e: unknown): boolean {
  return !(e as { response?: unknown })?.response;
}

function leerError(e: unknown): ErrorCarga {
  if (sinRespuesta(e)) {
    return { mensaje: "No hay señal o el servidor no respondió. Revisa la conexión y vuelve a subir la base." };
  }
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (detail && typeof detail === "object" && "faltantes" in detail) {
    const d = detail as ColumnasFaltantes;
    return { mensaje: "Este archivo no es una base de despacho de iMile", faltantes: d.faltantes, columnasArchivo: d.columnas_archivo };
  }
  return { mensaje: typeof detail === "string" ? detail : "No se pudo subir el archivo" };
}

/**
 * Paso 1.4: subir desde el celular la base de despacho que llega por WhatsApp.
 * El Excel se elige del celular (carpeta de documentos de WhatsApp), se sectoriza y queda
 * listo para los cruces del escaneo. Las direcciones sin sector se corrigen aquí mismo.
 */
export function SubirDespachoPage() {
  const inputRef = useRef<HTMLInputElement>(null);
  const [archivo, setArchivo] = useState<File | null>(null);
  const [fEmi, setFEmi] = useState(hoyBogota());
  const [resultado, setResultado] = useState<CargaDespachoResult | null>(null);
  const [error, setError] = useState<ErrorCarga | null>(null);
  const [intento, setIntento] = useState(0);
  const [tareaId, setTareaIdState] = useState<string | null>(leerTareaGuardada);

  function setTareaId(id: string | null) {
    guardarTarea(id);
    setTareaIdState(id);
  }

  const tarea = useQuery({
    queryKey: ["carga-despacho-imile", tareaId],
    queryFn: async () => (await paquetesDespachoApi.estadoCarga(tareaId!)).data,
    enabled: !!tareaId,
    refetchInterval: CONSULTA_ESTADO_MS,
    // Sin señal se sigue preguntando; si el servidor ya no conoce la tarea, se para
    retry: (_n, e) => !esNoEncontrada(e),
    retryDelay: CONSULTA_ESTADO_MS,
  });

  useEffect(() => {
    const t = tarea.data;
    if (!t || t.tarea_id !== tareaId) return;
    if (t.estado === "listo" && t.resultado) {
      setResultado(t.resultado);
      setError(null);
      setTareaId(null);
    } else if (t.estado === "error") {
      setResultado(null);
      setError({ mensaje: t.mensaje ?? "No se pudo completar la base con iMile" });
      setTareaId(null);
    }
  }, [tarea.data, tareaId]);

  useEffect(() => {
    if (tareaId && esNoEncontrada(tarea.error)) {
      setError(leerError(tarea.error));
      setTareaId(null);
    }
  }, [tarea.error, tareaId]);

  const cargar = useMutation({
    mutationFn: async () => {
      for (let i = 1; ; i++) {
        setIntento(i);
        try {
          return (await paquetesDespachoApi.cargar(archivo!, fEmi, ESPERA_SUBIDA_MS)).data;
        } catch (e) {
          if (!sinRespuesta(e) || i >= INTENTOS_SUBIDA) throw e;
          await esperar(2000 * 2 ** (i - 1)); // 2 s, 4 s, 8 s
        }
      }
    },
    onSuccess: (data) => {
      setError(null);
      if (esTarea(data)) {
        setResultado(null);
        setTareaId(data.tarea_id);
      } else {
        setResultado(data);
      }
    },
    onError: (e) => {
      setResultado(null);
      setError(leerError(e));
    },
  });

  function elegirArchivo(file: File | null) {
    setTareaId(null);
    setArchivo(file);
    setResultado(null);
    setError(null);
  }

  function otraBase() {
    elegirArchivo(null);
    if (inputRef.current) inputRef.current.value = "";
  }

  return (
    <div className="min-h-screen bg-gray-50 p-4">
      <div className="mx-auto w-full max-w-md space-y-4">
        <FlujoPaquetesNav />
        <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6">
          <div className="flex items-start gap-3 mb-1">
            <h1 className="min-w-0 flex-1 text-2xl font-bold text-gray-900">Subir base de despacho</h1>
            <CerrarSesionBoton />
          </div>
          <p className="text-sm text-gray-500 mb-5">
            Elige el Excel que llegó por WhatsApp. Se guarda y se sectoriza para los cruces del escaneo.
            Si solo trae las guías (Waybill No.), los datos se traen solos de iMile.
          </p>

          <input
            ref={inputRef}
            type="file"
            accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            className="hidden"
            onChange={(e) => elegirArchivo(e.target.files?.[0] ?? null)}
          />
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="w-full flex items-center gap-3 border-2 border-dashed border-gray-300 rounded-lg px-4 py-4 text-left hover:border-primary transition-colors"
          >
            <FileSpreadsheet className="shrink-0 text-primary" size={28} />
            <span className="min-w-0">
              <span className="block text-sm font-medium text-gray-900 truncate">
                {archivo ? archivo.name : "Elegir archivo Excel (.xlsx)"}
              </span>
              <span className="block text-xs text-gray-500">
                {archivo ? `${(archivo.size / 1024).toFixed(0)} KB · tocar para cambiar` : "Desde Documentos de WhatsApp"}
              </span>
            </span>
          </button>

          <label className="block text-sm font-medium text-gray-700 mt-4 mb-1" htmlFor="f_emi">
            Fecha de ingreso
          </label>
          <input
            id="f_emi"
            type="date"
            value={fEmi}
            onChange={(e) => setFEmi(e.target.value)}
            className="w-full border border-gray-300 rounded-lg px-3 py-3 text-base focus:ring-2 focus:ring-primary focus:border-primary outline-none"
          />

          <button
            type="button"
            disabled={!archivo || !fEmi || cargar.isPending || !!tareaId}
            onClick={() => cargar.mutate()}
            className="w-full inline-flex items-center justify-center gap-2 bg-primary hover:bg-primary-hover text-white font-medium py-3 rounded-lg text-base transition-colors disabled:opacity-40 disabled:cursor-not-allowed mt-5"
          >
            <Upload size={18} />
            {cargar.isPending
              ? intento > 1 ? `Sin señal, reintentando (${intento}/${INTENTOS_SUBIDA})...` : "Subiendo y sectorizando..."
              : "Subir base"}
          </button>

          {error && (
            <div role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
              <p className="font-medium">{error.mensaje}</p>
              {error.faltantes && (
                <>
                  <p className="mt-2 font-medium">Faltan estas columnas:</p>
                  <ul className="list-disc pl-5">
                    {error.faltantes.map((f) => <li key={f}>{f}</li>)}
                  </ul>
                  <p className="mt-2 font-medium">El archivo trae:</p>
                  <p className="text-xs break-words">{error.columnasArchivo?.join(" · ")}</p>
                </>
              )}
            </div>
          )}
        </div>

        {tareaId && <ProgresoImile tarea={tarea.data?.tarea_id === tareaId ? tarea.data : undefined} sinSenal={tarea.isError} />}

        {resultado && <Resultado resultado={resultado} onOtraBase={otraBase} />}
      </div>
    </div>
  );
}

function ProgresoImile({ tarea, sinSenal }: { tarea?: TareaCargaDespacho; sinSenal: boolean }) {
  const sectorizando = tarea?.estado === "sectorizando";
  const total = tarea?.total_seriales ?? 0;
  const pasos = [
    { texto: `Consultar en iMile${total ? ` (${total} guías)` : ""}`, hecho: sectorizando, activo: !sectorizando },
    { texto: "Guardar y sectorizar", hecho: false, activo: sectorizando },
  ];
  return (
    <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6" aria-live="polite">
      <p className="text-sm font-medium text-gray-900">El archivo solo trae las guías</p>
      <p className="text-xs text-gray-500 mb-4">
        Se están trayendo de iMile el nombre, el teléfono y la dirección. Puede tardar un par de minutos;
        si cierras esta página, al volver sigue el avance.
      </p>
      <div className="h-2 w-full overflow-hidden rounded-full bg-gray-100 mb-4">
        <div className={`h-full rounded-full bg-primary animate-pulse ${sectorizando ? "w-3/4" : "w-1/3"}`} />
      </div>
      <ol className="space-y-2 text-sm">
        {pasos.map((p) => (
          <li key={p.texto} className={`flex items-center gap-2 ${p.activo || p.hecho ? "text-gray-900" : "text-gray-400"}`}>
            {p.hecho ? (
              <CheckCircle2 size={16} className="text-green-600" />
            ) : p.activo ? (
              <Loader2 size={16} className="animate-spin text-primary" />
            ) : (
              <span className="inline-block h-4 w-4 rounded-full border border-gray-300" />
            )}
            {p.texto}
          </li>
        ))}
      </ol>
      {sinSenal && <p className="text-xs mt-3 text-amber-700">Sin señal: se sigue preguntando…</p>}
    </div>
  );
}

function Resultado({ resultado, onOtraBase }: { resultado: CargaDespachoResult; onOtraBase: () => void }) {
  const pendientes = resultado.sin_sector.length;
  const noEncontrados = resultado.no_encontrados_imile ?? [];
  return (
    <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6">
      <div className="flex items-center gap-2 text-green-700 mb-4">
        <CheckCircle2 size={22} />
        <h2 className="text-lg font-semibold">Base guardada</h2>
      </div>

      <dl className="grid grid-cols-2 gap-3 text-center">
        <Dato etiqueta="Paquetes" valor={resultado.total} />
        <Dato etiqueta="Nuevos" valor={resultado.creados} />
        <Dato etiqueta="Reemplazados" valor={resultado.reemplazados} />
        <Dato etiqueta="Sin sector" valor={pendientes} alerta={pendientes > 0} />
        <Dato etiqueta="Devoluciones (fuera de zona)" valor={resultado.devoluciones} ancho />
      </dl>

      {noEncontrados.length > 0 && (
        <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
          <p className="flex items-center gap-2 font-medium">
            <AlertTriangle size={16} /> iMile no encontró {noEncontrados.length} guía{noEncontrados.length === 1 ? "" : "s"}
          </p>
          <p className="text-xs mt-1">No se guardaron. Revísalas en iMile:</p>
          <p className="text-xs font-mono break-words mt-1">{noEncontrados.join(" · ")}</p>
        </div>
      )}

      {resultado.devoluciones > 0 && <DescargarDevoluciones fEmi={resultado.f_emi} />}

      {pendientes > 0 && (
        <div className="mt-5">
          <p className="text-sm font-medium text-gray-900">Corrige estas direcciones</p>
          <p className="text-xs text-gray-500 mb-3">
            No se pudieron ubicar. Escribe la dirección bien (ej. CL 64 # 25-12) y guarda.
          </p>
          <ul className="space-y-3">
            {resultado.sin_sector.map((p) => <CorregirDireccion key={p.serial} paquete={p} />)}
          </ul>
        </div>
      )}

      <Link
        to="/escaneo-tulas"
        className="w-full mt-5 inline-flex items-center justify-center gap-2 bg-primary hover:bg-primary-hover text-white font-medium py-2.5 rounded-lg text-sm"
      >
        Ir a escanear tulas <ArrowRight size={16} />
      </Link>

      <button
        type="button"
        onClick={onOtraBase}
        className="w-full mt-2 border border-gray-300 text-gray-700 font-medium py-2.5 rounded-lg text-sm hover:bg-gray-50"
      >
        Subir otra base
      </button>
    </div>
  );
}

function DescargarDevoluciones({ fEmi }: { fEmi: string }) {
  const descargar = useMutation({
    mutationFn: async () => {
      const r = await paquetesDespachoApi.devolucionesExcel(fEmi);
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `devoluciones_${fEmi}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    },
  });

  return (
    <>
      <button
        type="button"
        disabled={descargar.isPending}
        onClick={() => descargar.mutate()}
        className="w-full mt-4 inline-flex items-center justify-center gap-2 border border-primary text-primary font-medium py-2.5 rounded-lg text-sm hover:bg-gray-50 disabled:opacity-40"
      >
        <Download size={16} />
        {descargar.isPending ? "Preparando Excel..." : "Descargar devoluciones (Excel)"}
      </button>
      {descargar.isError && <p className="text-xs mt-2 text-red-600">No se pudo descargar el Excel</p>}
    </>
  );
}

function Dato({ etiqueta, valor, alerta = false, ancho = false }: {
  etiqueta: string; valor: number; alerta?: boolean; ancho?: boolean;
}) {
  return (
    <div className={`rounded-lg p-3 ${alerta ? "bg-amber-50" : "bg-gray-50"} ${ancho ? "col-span-2" : ""}`}>
      <dd className={`text-2xl font-bold ${alerta ? "text-amber-700" : "text-gray-900"}`}>{valor}</dd>
      <dt className="text-xs text-gray-500">{etiqueta}</dt>
    </div>
  );
}

function CorregirDireccion({ paquete }: { paquete: PaqueteSinSector }) {
  const [direccion, setDireccion] = useState(paquete.direccion ?? "");
  const corregir = useMutation({
    mutationFn: () => paquetesDespachoApi.corregirDireccion(paquete.serial, direccion).then((r) => r.data),
  });
  const corregido = corregir.data;
  const ubicado = corregido && corregido.localidad;

  return (
    <li className="rounded-lg border border-gray-200 p-3">
      <p className="text-xs text-gray-500">
        Serial <span className="font-mono text-gray-800">…{paquete.serial.slice(-4)}</span>
      </p>
      <p className="text-xs text-gray-500 break-words mb-2">{paquete.direccion}</p>
      <div className="flex gap-2">
        <input
          value={direccion}
          onChange={(e) => setDireccion(e.target.value)}
          className="min-w-0 flex-1 border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
        />
        <button
          type="button"
          disabled={!direccion.trim() || corregir.isPending}
          onClick={() => corregir.mutate()}
          className="shrink-0 bg-primary hover:bg-primary-hover text-white text-sm font-medium px-3 rounded-lg disabled:opacity-40"
        >
          {corregir.isPending ? "..." : "Guardar"}
        </button>
      </div>
      {corregido && (
        <p className={`text-xs mt-2 ${ubicado ? "text-green-700" : "text-amber-700"}`}>
          {ubicado
            ? `✓ ${corregido.localidad}${corregido.zona ? ` · zona ${corregido.zona}` : " · fuera de zona"}`
            : "Todavía no se puede ubicar, revisa la dirección"}
        </p>
      )}
      {corregir.isError && <p className="text-xs mt-2 text-red-600">No se pudo guardar</p>}
    </li>
  );
}
