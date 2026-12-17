import { useState, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { Upload, ArrowLeft, CheckCircle, AlertCircle, FileText, Info } from "lucide-react";
import { ordenesApi, type CargaMasivaResult } from "@/api/ordenes";
import { comprimirCsv } from "@/utils/comprimir";

// Debe coincidir con MAX_UPLOAD_BYTES en backend/app/routers/ordenes.py
const MAX_MB = 150;
const MAX_BYTES = MAX_MB * 1024 * 1024;

function formatSize(bytes: number) {
  return bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} MB`
    : `${(bytes / 1024).toFixed(1)} KB`;
}

export function CargaMasivaPage() {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<CargaMasivaResult | null>(null);
  const [error, setError] = useState("");
  const [avance, setAvance] = useState(0); // % subido; en 100 el servidor está procesando

  async function handleUpload() {
    if (!file) return;
    if (file.size > MAX_BYTES) {
      setError(
        `El archivo pesa ${formatSize(file.size)} y el máximo son ${MAX_MB} MB. ` +
          "Genera el dashboard con una ventana de fechas más corta (updateDashboard.py --dias 60).",
      );
      return;
    }
    setLoading(true);
    setAvance(0);
    setResult(null);
    setError("");
    try {
      const r = await ordenesApi.cargaMasiva(await comprimirCsv(file), setAvance);
      setResult(r.data);
    } catch (e: unknown) {
      const resp = (e as { response?: { status?: number; data?: { detail?: string } } })?.response;
      setError(
        resp?.status === 401
          ? "La subida tardó más de lo que dura el permiso de la sesión (5 minutos) y no se procesó. " +
            "Vuelve a intentarlo con una conexión más rápida o con un archivo más pequeño."
          : resp?.data?.detail ?? "Error al procesar el archivo",
      );
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="max-w-2xl">
      <button
        onClick={() => navigate("/ordenes")}
        className="flex items-center gap-2 text-sm text-gray-500 hover:text-gray-900 mb-6 transition-colors"
      >
        <ArrowLeft size={16} />
        Volver a órdenes
      </button>

      <h1 className="text-xl font-semibold text-gray-900 mb-1">Carga masiva de órdenes</h1>
      <div className="my-4 bg-blue-50 border border-blue-200 rounded-xl p-4 flex items-start gap-3">
        <Info size={18} className="text-blue-600 flex-shrink-0 mt-0.5" />
        <p className="text-sm text-blue-900">
          <span className="font-medium">Ya no hace falta subir dashboard.csv.</span> El ERP toma esos datos
          directamente del SCO durante el día y hace una actualización completa a las 3:35 a. m. El informe
          Delivered de iMile y los demás archivos sí se siguen subiendo aquí.
        </p>
      </div>
      <div className="text-sm text-gray-500 mb-6 space-y-1">
        <p><span className="font-medium">CSV manual:</span>{" "}
          <code className="bg-gray-100 px-1 rounded text-xs">orden, serial, fecha_recepcion, nombre_cliente, tipo_servicio, ambito</code>
        </p>
        <p><span className="font-medium">iMile histórico:</span>{" "}
          <code className="bg-gray-100 px-1 rounded text-xs">orden, serial, f_esc, f_emi, no_entidad, ciudad1</code>
          {" "}— tipo_servicio='sobre', ambito derivado de ciudad1. f_esc (fecha real de escáner)
          se usa si viene; si no, se aproxima con f_emi
        </p>
        <p><span className="font-medium">iMile escáner:</span>{" "}
          <code className="bg-gray-100 px-1 rounded text-xs">orden, serial, f_emi, no_entidad</code>
          {" "}+ columna <code className="bg-gray-100 px-1 rounded text-xs">Waybill No.</code>
          {" "}— tipo_servicio='paquete', ambito='bogota'
        </p>
        <p><span className="font-medium">Carryt entrega:</span>{" "}
          <code className="bg-gray-100 px-1 rounded text-xs">Cliente, fecha, serial, cod_men, nombre_mensajero</code>
          {" "}— crea el serial si no existe (orden sintética por día, paquete/bogotá) y asigna cod_men/mensajero marcando la gestión como Entrega
        </p>
        <p className="text-gray-400">Opcionales: <code className="bg-gray-100 px-1 rounded text-xs">planilla, cod_men</code> · Solo filas con fecha ≥ 2026-01-01</p>
      </div>

      {/* Zona de drop */}
      <div
        onClick={() => inputRef.current?.click()}
        className="border-2 border-dashed border-gray-300 rounded-xl p-10 text-center cursor-pointer hover:border-primary hover:bg-blue-50 transition-colors"
      >
        <input
          ref={inputRef}
          type="file"
          accept=".csv,.xlsx"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) { setFile(f); setResult(null); setError(""); }
          }}
        />
        {file ? (
          <div className="flex flex-col items-center gap-2">
            <FileText size={32} className="text-primary" />
            <p className="font-medium text-gray-900">{file.name}</p>
            <p className="text-sm text-gray-500">{formatSize(file.size)}</p>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-2">
            <Upload size={32} className="text-gray-400" />
            <p className="font-medium text-gray-700">Arrastra el archivo aquí o haz clic para seleccionar</p>
            <p className="text-xs text-gray-400">CSV o Excel (.xlsx) · máx {MAX_MB} MB</p>
          </div>
        )}
      </div>

      {file && !result && (
        <button
          onClick={handleUpload}
          disabled={loading}
          className="mt-4 w-full bg-primary hover:bg-primary-hover text-white font-medium py-3 rounded-xl text-sm transition-colors disabled:opacity-60 flex items-center justify-center gap-2"
        >
          {loading ? (
            <>
              <span className="animate-spin inline-block w-4 h-4 border-2 border-white border-t-transparent rounded-full" />
              {avance < 100 ? `Subiendo… ${avance} %` : "Procesando…"}
            </>
          ) : (
            <>
              <Upload size={16} />
              Procesar e insertar en base de datos
            </>
          )}
        </button>
      )}

      {error && (
        <div className="mt-4 bg-red-50 border border-red-200 rounded-xl p-4 flex items-start gap-3">
          <AlertCircle size={18} className="text-red-500 flex-shrink-0 mt-0.5" />
          <p className="text-sm text-red-700">{error}</p>
        </div>
      )}

      {result && (
        <div className="mt-6 space-y-4">
          {/* Resumen */}
          <div className="bg-white rounded-xl border border-gray-200 p-5">
            <div className="flex items-center gap-2 mb-4">
              <CheckCircle size={20} className="text-green-500" />
              <h2 className="font-semibold text-gray-900">Resultado del procesamiento</h2>
            </div>
            <div className="grid grid-cols-2 gap-3 text-sm">
              {[
                { label: "Filas leídas", value: result.total_filas },
                { label: "Filas ignoradas (antes 2026)", value: result.filas_ignoradas, color: "text-gray-400" },
                { label: "Seriales nuevos", value: result.seriales_nuevos, color: "text-green-700" },
                { label: "Seriales actualizados", value: result.seriales_actualizados, color: "text-teal-700" },
                { label: "Órdenes nuevas", value: result.ordenes_nuevas, color: "text-blue-700" },
                { label: "Órdenes actualizadas", value: result.ordenes_actualizadas, color: "text-orange-600" },
              ].map(({ label, value, color }) => (
                <div key={label} className="bg-gray-50 rounded-lg p-3">
                  <p className="text-xs text-gray-500">{label}</p>
                  <p className={`text-2xl font-bold ${color ?? "text-gray-900"}`}>{value}</p>
                </div>
              ))}
            </div>
          </div>

          {/* Errores */}
          {result.errores.length > 0 && (
            <div className="bg-yellow-50 border border-yellow-200 rounded-xl p-4">
              <div className="flex items-center gap-2 mb-3">
                <AlertCircle size={16} className="text-yellow-600" />
                <p className="text-sm font-medium text-yellow-800">
                  {result.errores.length} advertencia{result.errores.length !== 1 ? "s" : ""}
                </p>
              </div>
              <ul className="space-y-1 max-h-48 overflow-y-auto">
                {result.errores.map((e, i) => (
                  <li key={i} className="text-xs text-yellow-700 font-mono bg-yellow-100 px-2 py-1 rounded">
                    {e}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="flex gap-3">
            <button
              onClick={() => { setFile(null); setResult(null); if (inputRef.current) inputRef.current.value = ""; }}
              className="flex-1 border border-gray-300 text-gray-700 py-2 rounded-lg text-sm hover:bg-gray-50"
            >
              Cargar otro archivo
            </button>
            <button
              onClick={() => navigate("/ordenes")}
              className="flex-1 bg-primary hover:bg-primary-hover text-white py-2 rounded-lg text-sm font-medium"
            >
              Ver órdenes
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
