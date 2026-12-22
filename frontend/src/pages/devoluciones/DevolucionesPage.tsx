import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Upload, AlertCircle, CheckCircle, FileText, FileDown, Search, Download, Pencil, Plus, X } from "lucide-react";
import { devolucionesApi, type Devolucion } from "@/api/devoluciones";
import { extraerErrorBlob } from "@/utils/blobError";
import { VerificarSerialesTab } from "./VerificarSerialesTab";
import { CanceladosTab } from "./CanceladosTab";

const ESTADOS_SUGERIDOS = ["transito", "entregado", "no_ubicado", "reasignado", "devolucion", "cancelado"];

function formatFecha(iso: string) {
  return new Date(iso).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" });
}

function EstadoSelect({ id, estado }: { id: number; estado: string }) {
  const queryClient = useQueryClient();
  const [valor, setValor] = useState(estado);

  const mutation = useMutation({
    mutationFn: (nuevoEstado: string) => devolucionesApi.updateEstado(id, nuevoEstado),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["devoluciones"] }),
    onError: () => setValor(estado),
  });

  const opciones = ESTADOS_SUGERIDOS.includes(estado)
    ? ESTADOS_SUGERIDOS
    : [estado, ...ESTADOS_SUGERIDOS];

  return (
    <select
      value={valor}
      onChange={(e) => {
        const nuevo = e.target.value;
        setValor(nuevo);
        mutation.mutate(nuevo);
      }}
      disabled={mutation.isPending}
      className="text-xs border border-gray-200 rounded-lg px-2 py-1 bg-white disabled:opacity-50"
    >
      {opciones.map((op) => (
        <option key={op} value={op}>
          {op}
        </option>
      ))}
    </select>
  );
}

function NuevaDevolucionForm({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [form, setForm] = useState({
    serial: "",
    nombre: "",
    telefono: "",
    direccion: "",
    localidad: "",
    estado: "transito",
  });
  const [error, setError] = useState("");

  const crearMutation = useMutation({
    mutationFn: () =>
      devolucionesApi.create({
        serial: form.serial.trim(),
        nombre: form.nombre.trim() || undefined,
        telefono: form.telefono.trim() || undefined,
        direccion: form.direccion.trim() || undefined,
        localidad: form.localidad.trim() || undefined,
        estado: form.estado,
      }),
    onSuccess: onCreated,
    onError: (e: unknown) => {
      const msg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(msg ?? "Error al crear la devolución");
    },
  });

  function campo(clave: keyof typeof form) {
    return {
      value: form[clave],
      onChange: (e: React.ChangeEvent<HTMLInputElement>) =>
        setForm((f) => ({ ...f, [clave]: e.target.value })),
    };
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.serial.trim()) {
      setError("El serial es obligatorio");
      return;
    }
    setError("");
    crearMutation.mutate();
  }

  return (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 p-4">
      <div className="bg-white rounded-xl shadow-lg w-full max-w-md max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between px-6 py-4 border-b border-gray-200 sticky top-0 bg-white">
          <h2 className="font-semibold text-gray-900">Nueva devolución</h2>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600">
            <X size={20} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          <div>
            <label className="block text-xs font-medium text-gray-700 mb-1">Serial *</label>
            <input {...campo("serial")}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm font-mono focus:ring-2 focus:ring-primary outline-none" />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-700 mb-1">Nombre</label>
            <input {...campo("nombre")}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none" />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-700 mb-1">Teléfono</label>
            <input {...campo("telefono")}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none" />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-700 mb-1">Dirección</label>
            <input {...campo("direccion")}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none" />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-700 mb-1">Localidad</label>
            <input {...campo("localidad")}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none" />
          </div>
          <div>
            <label className="block text-xs font-medium text-gray-700 mb-1">Estado</label>
            <select
              value={form.estado}
              onChange={(e) => setForm((f) => ({ ...f, estado: e.target.value }))}
              className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm bg-white focus:ring-2 focus:ring-primary outline-none"
            >
              {ESTADOS_SUGERIDOS.map((op) => (
                <option key={op} value={op}>{op}</option>
              ))}
            </select>
          </div>

          {error && <p className="text-sm text-red-600 bg-red-50 rounded-lg px-3 py-2">{error}</p>}

          <div className="flex justify-end gap-3">
            <button type="button" onClick={onClose}
              className="px-4 py-2 text-sm text-gray-600 border border-gray-300 rounded-lg hover:bg-gray-50">
              Cancelar
            </button>
            <button type="submit" disabled={crearMutation.isPending}
              className="px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-60">
              {crearMutation.isPending ? "Guardando..." : "Guardar"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

const CAMPOS_CONTACTO = [
  { clave: "nombre", label: "Nombre", max: 255 },
  { clave: "telefono", label: "Teléfono", max: 20 },
  { clave: "direccion", label: "Dirección", max: undefined },
  { clave: "localidad", label: "Localidad", max: 100 },
] as const;

function EditarDevolucionForm({
  devolucion,
  onClose,
  onSaved,
}: {
  devolucion: Devolucion;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [form, setForm] = useState({
    nombre: devolucion.nombre ?? "",
    telefono: devolucion.telefono ?? "",
    direccion: devolucion.direccion ?? "",
    localidad: devolucion.localidad ?? "",
  });
  const [error, setError] = useState("");

  const guardarMutation = useMutation({
    mutationFn: () => devolucionesApi.update(devolucion.id, form),
    onSuccess: onSaved,
    onError: (e: unknown) => {
      // En un 422 `detail` es una lista de objetos, no un texto.
      const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      setError(typeof detail === "string" ? detail : "Error al guardar los cambios");
    },
  });

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    guardarMutation.mutate();
  }

  return (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 p-4">
      <div className="bg-white rounded-xl shadow-lg w-full max-w-md max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between px-6 py-4 border-b border-gray-200 sticky top-0 bg-white">
          <div>
            <h2 className="font-semibold text-gray-900">Editar devolución</h2>
            <p className="text-xs text-gray-500 font-mono">{devolucion.serial}</p>
          </div>
          <button type="button" onClick={onClose} aria-label="Cerrar" className="text-gray-400 hover:text-gray-600">
            <X size={20} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {CAMPOS_CONTACTO.map(({ clave, label, max }) => (
            <div key={clave}>
              <label htmlFor={`editar-${clave}`} className="block text-xs font-medium text-gray-700 mb-1">
                {label}
              </label>
              <input
                id={`editar-${clave}`}
                value={form[clave]}
                maxLength={max}
                onChange={(e) => setForm((f) => ({ ...f, [clave]: e.target.value }))}
                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-primary outline-none"
              />
            </div>
          ))}

          <p className="text-xs text-gray-500">
            Si vuelves a subir un Excel con este serial, sus datos reemplazan estos cambios.
          </p>

          {error && <p className="text-sm text-red-600 bg-red-50 rounded-lg px-3 py-2">{error}</p>}

          <div className="flex justify-end gap-3">
            <button type="button" onClick={onClose}
              className="px-4 py-2 text-sm text-gray-600 border border-gray-300 rounded-lg hover:bg-gray-50">
              Cancelar
            </button>
            <button type="submit" disabled={guardarMutation.isPending}
              className="px-4 py-2 text-sm bg-primary hover:bg-primary-hover text-white rounded-lg font-medium disabled:opacity-60">
              {guardarMutation.isPending ? "Guardando..." : "Guardar"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

type Tab = "lista" | "verificar" | "cancelados";

export function DevolucionesPage() {
  const [tab, setTab] = useState<Tab>("lista");
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [uploadError, setUploadError] = useState("");
  const [estadoFiltro, setEstadoFiltro] = useState("");
  const [q, setQ] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [generando, setGenerando] = useState(false);
  const [errorDocumento, setErrorDocumento] = useState("");
  const [fechaReporte, setFechaReporte] = useState(() => new Date().toISOString().slice(0, 10));
  const [descargandoReporte, setDescargandoReporte] = useState(false);
  const [errorReporte, setErrorReporte] = useState("");
  const [showNuevaDevolucion, setShowNuevaDevolucion] = useState(false);
  const [editando, setEditando] = useState<Devolucion | null>(null);

  const queryClient = useQueryClient();

  const { data: devoluciones = [], isLoading, isError } = useQuery({
    queryKey: ["devoluciones", estadoFiltro, q],
    queryFn: () =>
      devolucionesApi
        .list({ estado: estadoFiltro || undefined, q: q || undefined })
        .then((r) => r.data),
  });

  useEffect(() => {
    setSelectedIds(new Set());
  }, [estadoFiltro, q]);

  function toggleRow(id: number) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleAll() {
    setSelectedIds((prev) => {
      const allSelected = devoluciones.length > 0 && devoluciones.every((d) => prev.has(d.id));
      return allSelected ? new Set() : new Set(devoluciones.map((d) => d.id));
    });
  }

  async function handleGenerarDocumento() {
    setGenerando(true);
    setErrorDocumento("");
    try {
      const seleccionadas = devoluciones.filter((d) => selectedIds.has(d.id));
      const r = await devolucionesApi.generarDocumento(
        seleccionadas.map((d) => ({
          serial: d.serial,
          nombre: d.nombre,
          direccion: d.direccion,
          localidad: d.localidad,
        }))
      );
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `acta_devolucion_${new Date().toISOString().slice(0, 10)}.docx`;
      a.click();
      URL.revokeObjectURL(url);
      setSelectedIds(new Set());
    } catch (e: unknown) {
      const msg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setErrorDocumento(msg ?? "Error al generar el documento");
    } finally {
      setGenerando(false);
    }
  }

  async function handleDescargarReporte() {
    setDescargandoReporte(true);
    setErrorReporte("");
    try {
      const r = await devolucionesApi.reporteDia(fechaReporte);
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `acta_devolucion_${fechaReporte}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: unknown) {
      setErrorReporte(await extraerErrorBlob(e));
    } finally {
      setDescargandoReporte(false);
    }
  }

  const cargaMutation = useMutation({
    mutationFn: (f: File) => devolucionesApi.cargaMasiva(f),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["devoluciones"] });
      setFile(null);
      if (inputRef.current) inputRef.current.value = "";
    },
    onError: (e: unknown) => {
      const msg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setUploadError(msg ?? "Error al procesar el archivo");
    },
  });

  function handleUpload() {
    if (!file) return;
    setUploadError("");
    cargaMutation.mutate(file);
  }

  const resultado = cargaMutation.data?.data;

  return (
    <div>
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-gray-900">Devoluciones</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            Seriales devueltos, cargados desde Excel. Al subir un archivo, los seriales
            nuevos entran con estado "transito"; los que ya existen solo actualizan sus
            datos de contacto (el estado no se pisa).
          </p>
        </div>
        <button
          type="button"
          onClick={() => setShowNuevaDevolucion(true)}
          className="flex items-center gap-2 bg-primary hover:bg-primary-hover text-white px-4 py-2 rounded-lg text-sm font-medium transition-colors flex-shrink-0"
        >
          <Plus size={16} />
          Nueva devolución
        </button>
      </div>

      <div className="flex border-b border-gray-200 mb-4">
        <button
          onClick={() => setTab("lista")}
          className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
            tab === "lista" ? "border-primary text-primary" : "border-transparent text-gray-500 hover:text-gray-700"
          }`}
        >
          Lista de devoluciones
        </button>
        <button
          onClick={() => setTab("verificar")}
          className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
            tab === "verificar" ? "border-primary text-primary" : "border-transparent text-gray-500 hover:text-gray-700"
          }`}
        >
          Verificar seriales
        </button>
        <button
          onClick={() => setTab("cancelados")}
          className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
            tab === "cancelados" ? "border-primary text-primary" : "border-transparent text-gray-500 hover:text-gray-700"
          }`}
        >
          Cancelados por la app
        </button>
      </div>

      {tab === "verificar" && <VerificarSerialesTab />}
      {tab === "cancelados" && <CanceladosTab />}

      {tab === "lista" && (
        <>
      {/* Reporte del día */}
      <div className="bg-white rounded-xl border border-gray-200 p-4 mb-6 flex items-center gap-3 flex-wrap">
        <label className="text-sm font-medium text-gray-700">
          Reporte de devoluciones del día
        </label>
        <input
          type="date"
          value={fechaReporte}
          onChange={(e) => setFechaReporte(e.target.value)}
          className="border border-gray-300 rounded-lg px-2 py-1.5 text-sm"
        />
        <button
          type="button"
          onClick={handleDescargarReporte}
          disabled={descargandoReporte || !fechaReporte}
          className="inline-flex items-center gap-2 bg-gray-800 hover:bg-gray-900 text-white font-medium px-4 py-2 rounded-lg text-sm transition-colors disabled:opacity-50"
        >
          <Download size={16} />
          {descargandoReporte ? "Generando..." : "Descargar reporte (PDF)"}
        </button>
        {errorReporte && <p className="text-sm text-red-600">{errorReporte}</p>}
      </div>

      {/* Zona de carga */}
      <div className="bg-white rounded-xl border border-gray-200 p-5 mb-6">
        <h2 className="text-sm font-semibold text-gray-900 mb-3">Cargar Excel</h2>
        <p className="text-xs text-gray-500 mb-3">
          Columnas requeridas: <code className="bg-gray-100 px-1 rounded">serial, nombre, telefono, direccion, localidad</code>
        </p>
        <div
          onClick={() => inputRef.current?.click()}
          className="border-2 border-dashed border-gray-300 rounded-xl p-6 text-center cursor-pointer hover:border-primary hover:bg-blue-50 transition-colors"
        >
          <input
            ref={inputRef}
            type="file"
            accept=".xlsx"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) {
                setFile(f);
                setUploadError("");
                cargaMutation.reset();
              }
            }}
          />
          {file ? (
            <div className="flex flex-col items-center gap-1.5">
              <FileText size={24} className="text-primary" />
              <p className="text-sm font-medium text-gray-900">{file.name}</p>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-1.5">
              <Upload size={24} className="text-gray-400" />
              <p className="text-sm text-gray-700">Arrastra el archivo aquí o haz clic para seleccionar</p>
              <p className="text-xs text-gray-400">Excel (.xlsx)</p>
            </div>
          )}
        </div>

        {file && !resultado && (
          <button
            onClick={handleUpload}
            disabled={cargaMutation.isPending}
            className="mt-3 w-full bg-primary hover:bg-primary-hover text-white font-medium py-2.5 rounded-xl text-sm transition-colors disabled:opacity-60 flex items-center justify-center gap-2"
          >
            {cargaMutation.isPending ? (
              <>
                <span className="animate-spin inline-block w-4 h-4 border-2 border-white border-t-transparent rounded-full" />
                Procesando...
              </>
            ) : (
              <>
                <Upload size={16} />
                Procesar e insertar en base de datos
              </>
            )}
          </button>
        )}

        {uploadError && (
          <div className="mt-3 bg-red-50 border border-red-200 rounded-xl p-3 flex items-start gap-2">
            <AlertCircle size={16} className="text-red-500 flex-shrink-0 mt-0.5" />
            <p className="text-sm text-red-700">{uploadError}</p>
          </div>
        )}

        {resultado && (
          <div className="mt-3 bg-green-50 border border-green-200 rounded-xl p-3">
            <div className="flex items-center gap-2 mb-2">
              <CheckCircle size={16} className="text-green-500" />
              <p className="text-sm font-medium text-gray-900">
                {resultado.total_filas} filas · {resultado.nuevas} nuevas · {resultado.actualizadas} actualizadas
              </p>
            </div>
            {resultado.errores.length > 0 && (
              <ul className="space-y-1 mt-2">
                {resultado.errores.map((e, i) => (
                  <li key={i} className="text-xs text-yellow-700 font-mono bg-yellow-100 px-2 py-1 rounded">
                    {e}
                  </li>
                ))}
              </ul>
            )}
            <button
              onClick={() => {
                cargaMutation.reset();
                setFile(null);
                if (inputRef.current) inputRef.current.value = "";
              }}
              className="mt-2 text-xs text-primary hover:underline"
            >
              Cargar otro archivo
            </button>
          </div>
        )}
      </div>

      {/* Filtros */}
      <div className="flex items-center gap-3 mb-4">
        <div className="relative flex-1 max-w-xs">
          <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-gray-400" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Buscar por serial o nombre"
            className="w-full pl-8 pr-3 py-1.5 text-sm border border-gray-200 rounded-lg"
          />
        </div>
        <select
          value={estadoFiltro}
          onChange={(e) => setEstadoFiltro(e.target.value)}
          className="text-sm border border-gray-200 rounded-lg px-2 py-1.5"
        >
          <option value="">Todos los estados</option>
          {ESTADOS_SUGERIDOS.map((e) => (
            <option key={e} value={e}>{e}</option>
          ))}
        </select>
      </div>

      {/* Selección y generación de documento */}
      {selectedIds.size > 0 && (
        <div className="flex items-center justify-between gap-3 bg-primary/5 border border-primary/20 rounded-xl px-4 py-2.5 mb-4">
          <p className="text-sm text-gray-700">
            <span className="font-semibold">{selectedIds.size}</span> devolución
            {selectedIds.size === 1 ? "" : "es"} seleccionada{selectedIds.size === 1 ? "" : "s"}
          </p>
          <button
            type="button"
            onClick={handleGenerarDocumento}
            disabled={generando}
            className="inline-flex items-center gap-2 bg-primary hover:bg-primary-hover text-white font-medium px-4 py-2 rounded-lg text-sm transition-colors disabled:opacity-60"
          >
            <FileDown size={16} />
            {generando ? "Generando..." : "Generar documento"}
          </button>
        </div>
      )}

      {errorDocumento && (
        <div className="mb-4 bg-red-50 border border-red-200 rounded-xl p-3 flex items-start gap-2">
          <AlertCircle size={16} className="text-red-500 flex-shrink-0 mt-0.5" />
          <p className="text-sm text-red-700">{errorDocumento}</p>
        </div>
      )}

      {/* Tabla */}
      {isLoading ? (
        <p className="text-sm text-gray-500">Cargando...</p>
      ) : isError ? (
        <div className="bg-red-50 border border-red-200 rounded-xl p-4 flex items-start gap-3">
          <AlertCircle size={18} className="text-red-500 flex-shrink-0 mt-0.5" />
          <p className="text-sm text-red-700">Error al cargar las devoluciones.</p>
        </div>
      ) : devoluciones.length === 0 ? (
        <p className="text-sm text-gray-500">No hay devoluciones cargadas.</p>
      ) : (
        <div className="border border-gray-200 rounded-xl overflow-auto">
          <table className="min-w-full text-sm">
            <thead>
              <tr className="bg-gray-50 text-gray-500 text-xs">
                <th className="text-left px-3 py-2 font-medium w-8">
                  <input
                    type="checkbox"
                    checked={devoluciones.length > 0 && devoluciones.every((d) => selectedIds.has(d.id))}
                    onChange={toggleAll}
                    className="rounded border-gray-300"
                    aria-label="Seleccionar todas"
                  />
                </th>
                <th className="text-left px-3 py-2 font-medium">Serial</th>
                <th className="text-left px-3 py-2 font-medium">Nombre</th>
                <th className="text-left px-3 py-2 font-medium">Teléfono</th>
                <th className="text-left px-3 py-2 font-medium">Dirección</th>
                <th className="text-left px-3 py-2 font-medium">Localidad</th>
                <th className="text-left px-3 py-2 font-medium">Estado</th>
                <th className="text-left px-3 py-2 font-medium">Actualizado</th>
                <th className="px-3 py-2 w-8" />
              </tr>
            </thead>
            <tbody>
              {devoluciones.map((d) => (
                <tr key={d.id} className="border-t border-gray-100">
                  <td className="px-3 py-2">
                    <input
                      type="checkbox"
                      checked={selectedIds.has(d.id)}
                      onChange={() => toggleRow(d.id)}
                      className="rounded border-gray-300"
                      aria-label={`Seleccionar ${d.serial}`}
                    />
                  </td>
                  <td className="px-3 py-2 text-gray-900 font-mono text-xs">{d.serial}</td>
                  <td className="px-3 py-2 text-gray-700">{d.nombre}</td>
                  <td className="px-3 py-2 text-gray-600">{d.telefono}</td>
                  <td className="px-3 py-2 text-gray-600 max-w-xs truncate" title={d.direccion ?? ""}>
                    {d.direccion}
                  </td>
                  <td className="px-3 py-2 text-gray-600">{d.localidad}</td>
                  <td className="px-3 py-2">
                    <EstadoSelect id={d.id} estado={d.estado} />
                  </td>
                  <td className="px-3 py-2 text-gray-400 text-xs">{formatFecha(d.fecha_actualizacion)}</td>
                  <td className="px-3 py-2">
                    <button
                      type="button"
                      onClick={() => setEditando(d)}
                      title="Editar datos"
                      aria-label={`Editar ${d.serial}`}
                      className="text-gray-400 hover:text-primary"
                    >
                      <Pencil size={15} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
        </>
      )}

      {editando && (
        <EditarDevolucionForm
          devolucion={editando}
          onClose={() => setEditando(null)}
          onSaved={() => {
            queryClient.invalidateQueries({ queryKey: ["devoluciones"] });
            setEditando(null);
          }}
        />
      )}

      {showNuevaDevolucion && (
        <NuevaDevolucionForm
          onClose={() => setShowNuevaDevolucion(false)}
          onCreated={() => {
            queryClient.invalidateQueries({ queryKey: ["devoluciones"] });
            setShowNuevaDevolucion(false);
          }}
        />
      )}
    </div>
  );
}
