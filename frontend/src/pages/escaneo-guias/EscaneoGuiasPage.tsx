import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { escaneoGuiasApi, yaCerrada, type Clase, type DatosEscaneo, type ResultadoArchivo } from "@/api/escaneoGuias";
import { errorDe } from "@/api/ingresoOrdenes";

const n = (x: number) => x.toLocaleString("es-CO");
const guias = (x: number) => `${n(x)} ${x === 1 ? "guía" : "guías"}`;
const dia = (menos = 0) => new Date(Date.now() - menos * 86_400_000).toLocaleDateString("en-CA", { timeZone: "America/Bogota" });
const DIAS_ATRAS = 25;

interface Lectura {
  id: number;
  codigo: string;
  ok: boolean;
  texto: string;
  avisos: string[];
  grupo?: number;
  /** Con qué se leyó, para poder corregirla aunque después se escoja otra cosa. */
  corregirCon?: DatosEscaneo;
}

/** Entregas y devoluciones, como a_ret_51 y el verificador del escáner en el SCO. */
export function EscaneoGuiasPage() {
  const qc = useQueryClient();
  const campo = useRef<HTMLInputElement>(null);
  const cola = useRef<Promise<void>>(Promise.resolve());
  const siguiente = useRef(1);
  const [clase, setClase] = useState<Clase>("E");
  const [motivoDev, setMotivoDev] = useState("");
  const [fecha, setFecha] = useState(dia());
  const [lote, setLote] = useState("");
  const [codMen, setCodMen] = useState("");
  const [lecturas, setLecturas] = useState<Lectura[]>([]);
  const [buenas, setBuenas] = useState(0);
  const [enCola, setEnCola] = useState(0);
  const [archivo, setArchivo] = useState<File | null>(null);
  const [subidos, setSubidos] = useState(0);  // vacía el campo del archivo después de registrarlo
  const [revisado, setRevisado] = useState<ResultadoArchivo | null>(null);
  const [aviso, setAviso] = useState<{ ok: boolean; texto: string } | null>(null);
  const [errorArchivo, setErrorArchivo] = useState("");

  const inicio = useQuery({ queryKey: ["escaneo-guias"], queryFn: escaneoGuiasApi.inicio });
  const modo = inicio.data?.modo;
  const encendida = modo === "piloto" || modo === "si";
  const movimientos = useQuery({ queryKey: ["escaneo-movimientos"], queryFn: escaneoGuiasApi.movimientos, enabled: encendida });
  const motivos = (inicio.data?.motivos ?? []).filter((m) => m.clase === clase);
  const codMot = clase === "E" ? motivos[0]?.cod_mot ?? "" : motivoDev;
  const datos: DatosEscaneo = { clase, cod_mot: codMot, fecha, lote, cod_men: codMen };
  const falta = !codMot ? "Escoge el motivo de la devolución." : !fecha ? "Escoge la fecha." : "";

  const refrescar = () => qc.invalidateQueries({ queryKey: ["escaneo-movimientos"] });
  // Si cambia algo de arriba, lo revisado del archivo ya no vale
  function cambiar(f: () => void) { f(); setRevisado(null); }

  // La pistola puede leer más rápido de lo que responde el servidor: cada lectura va en orden y con lo que
  // estaba escogido cuando se leyó
  function leer(codigo: string, d: DatosEscaneo, corregir = false) {
    setEnCola((x) => x + 1);
    cola.current = cola.current.then(async () => {
      const id = siguiente.current++;
      let l: Lectura;
      try {
        const r = await escaneoGuiasApi.leer(codigo, d, corregir);
        const partes = [r.serial, r.estado === "devuelta" ? `devuelta · ${r.motivo}` : r.estado, r.lote && `lote ${r.lote}`, r.cod_men && `mensajero ${r.cod_men}`];
        l = { id, codigo, ok: true, texto: partes.filter(Boolean).join(" · "), avisos: r.avisos, grupo: r.grupo };
        setBuenas((x) => x + 1);
        refrescar();
      } catch (e) {
        l = { id, codigo, ok: false, texto: errorDe(e, `No se pudo registrar ${codigo}. Lee otra vez.`), avisos: [], corregirCon: yaCerrada(e) ? d : undefined };
      }
      setLecturas((v) => [l, ...v].slice(0, 100));
      setEnCola((x) => x - 1);
    });
  }

  const subir = useMutation({
    mutationFn: ({ f, aplicar }: { f: File; aplicar: boolean }) => escaneoGuiasApi.archivo(f, datos, aplicar),
    onMutate: () => setErrorArchivo(""),
    onSuccess: (r) => { setRevisado(r); if (r.aplicado) { setArchivo(null); setSubidos((x) => x + 1); refrescar(); } },
    onError: (e) => { setRevisado(null); setErrorArchivo(errorDe(e, "No se pudo leer el archivo")); },
  });
  const deshacer = useMutation({
    mutationFn: (grupo: number) => escaneoGuiasApi.deshacer(grupo),
    onSuccess: (r) => setAviso({
      ok: true,
      texto: `${guias(r.guias)} ${r.guias === 1 ? "volvió" : "volvieron"} a como ${r.guias === 1 ? "estaba" : "estaban"}.`
        + (r.omitidas ? ` ${n(r.omitidas)} ya habían cambiado y se quedaron así.` : "")
        + (r.liquidadas ? ` ${n(r.liquidadas)} ya estaban liquidadas o editadas a mano: en Gestiones no cambian.` : ""),
    }),
    onError: (e) => setAviso({ ok: false, texto: errorDe(e, "No se pudo deshacer") }),
    onSettled: refrescar,
  });

  const ultima = lecturas[0];
  const boton = (c: Clase, texto: string) => (
    <button type="button" aria-pressed={clase === c} onClick={() => { cambiar(() => setClase(c)); campo.current?.focus(); }}
      className={`rounded border px-4 py-2 font-medium ${clase === c ? "border-primary bg-primary text-white" : "bg-white text-gray-700"}`}>{texto}</button>
  );
  const linea = (l: Lectura) => (
    <>
      {l.texto}
      {l.avisos.map((a) => <span key={a} className="block text-sm font-normal text-amber-800">{a}</span>)}
      {l.corregirCon && (
        <button type="button" className="ml-3 text-sm font-normal underline" onClick={() => {
          const d = l.corregirCon!;
          const nuevo = d.clase === "E" ? "entregada" : `devuelta (${inicio.data?.motivos.find((m) => m.clase === "D" && m.cod_mot === d.cod_mot)?.motivo})`;
          if (confirm(`¿Cambiar la guía ${l.codigo} a ${nuevo}?`)) {
            setLecturas((v) => v.map((x) => x.id === l.id ? { ...x, corregirCon: undefined } : x));
            leer(l.codigo, d, true);
          }
          campo.current?.focus();
        }}>Corregir</button>
      )}
    </>
  );

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold">Entregas y devoluciones</h1>
        <p className="text-sm text-gray-500">Registra lo que pasó con cada guía, con la pistola o con el archivo del escáner.</p>
      </div>
      {inicio.isError && <p className="text-sm text-red-700">{errorDe(inicio.error, "No se pudo cargar la página.")}</p>}
      {modo === "no" && (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Las entregas y devoluciones todavía se registran en el SCO.
        </p>
      )}
      {modo === "piloto" && (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Piloto: aquí solo se registran las guías de las órdenes ingresadas directo en el ERP. Las demás siguen en el SCO.
        </p>
      )}

      {encendida && (
        <>
          <section className="space-y-3 rounded-lg border bg-white p-4">
            <div className="flex flex-wrap items-end gap-3">
              <div className="flex gap-2">{boton("E", "Entrega")}{boton("D", "Devolución")}</div>
              {clase === "D" && (
                <label className="text-xs text-gray-600">Motivo
                  <select value={motivoDev} onChange={(e) => { cambiar(() => setMotivoDev(e.target.value)); campo.current?.focus(); }}
                    className="block rounded border px-2 py-2 text-sm">
                    <option value="">Escoge…</option>
                    {motivos.map((m) => <option key={m.cod_mot} value={m.cod_mot}>{m.cod_mot} · {m.motivo}</option>)}
                  </select>
                </label>
              )}
              <label className="text-xs text-gray-600">Fecha
                <input type="date" value={fecha} min={dia(DIAS_ATRAS)} max={dia()} onChange={(e) => cambiar(() => setFecha(e.target.value))}
                  className="block rounded border px-2 py-1.5 text-sm" />
              </label>
              <label className="text-xs text-gray-600">Lote
                <input value={lote} inputMode="numeric" maxLength={6} placeholder="su planilla"
                  onChange={(e) => cambiar(() => setLote(e.target.value.replace(/\D/g, "")))} className="block w-28 rounded border px-2 py-1.5 font-mono text-sm" />
              </label>
              <label className="text-xs text-gray-600">Mensajero
                <input value={codMen} maxLength={4} placeholder="el que la lleva"
                  onChange={(e) => cambiar(() => setCodMen(e.target.value.trim().toUpperCase()))} className="block w-36 rounded border px-2 py-1.5 font-mono text-sm" />
              </label>
            </div>
            <p className="text-xs text-gray-500">Si dejas vacíos el lote y el mensajero, quedan la planilla y el mensajero que ya tiene la guía.</p>

            <form onSubmit={(e) => {
              e.preventDefault();
              const codigo = campo.current?.value.trim();
              if (falta) return;  // el código se queda en el campo para volverlo a mandar
              if (campo.current) campo.current.value = "";
              if (codigo) leer(codigo, datos);
            }}>
              <label className="text-xs text-gray-600">Guía
                <input ref={campo} autoFocus autoComplete="off" maxLength={40}
                  className="mt-1 block w-full max-w-md rounded border-2 border-primary px-3 py-2 font-mono text-lg" />
              </label>
            </form>
            {falta && <p className="text-sm text-amber-800">{falta}</p>}
            <p className="text-sm text-gray-600">{guias(buenas)} en esta sesión{enCola > 0 && ` · procesando ${n(enCola)}…`}</p>
            {ultima && (
              <div role="status" className={`rounded px-3 py-3 text-lg font-semibold ${!ultima.ok ? "bg-red-100 text-red-900" : ultima.avisos.length ? "bg-amber-100 text-amber-900" : "bg-green-100 text-green-900"}`}>
                {linea(ultima)}
              </div>
            )}
            {lecturas.length > 1 && (
              <ul className="max-h-52 overflow-auto text-sm">
                {lecturas.slice(1).map((l) => <li key={l.id} className={l.ok ? "text-gray-700" : "text-red-700"}>{linea(l)}</li>)}
              </ul>
            )}
          </section>

          <section className="space-y-3 rounded-lg border bg-white p-4">
            <h2 className="font-semibold">Con el escáner de imágenes</h2>
            <p className="text-sm text-gray-600">
              Sube el <span className="font-mono">VCDEMO.LOG</span> de la carpeta del lote, o una lista en .txt o .csv con una guía por línea.
              Se registra con lo que escogiste arriba, y el lote es obligatorio: el número de la carpeta.
            </p>
            <div className="flex flex-wrap items-center gap-3">
              <input key={subidos} type="file" accept=".log,.txt,.csv" aria-label="Archivo del escáner"
                onChange={(e) => { setArchivo(e.target.files?.[0] ?? null); setRevisado(null); setErrorArchivo(""); }} className="text-sm" />
              <button type="button" disabled={!archivo || !lote || !!falta || subir.isPending} onClick={() => archivo && subir.mutate({ f: archivo, aplicar: false })}
                className="rounded border border-primary px-3 py-1.5 text-sm text-primary disabled:opacity-50">Revisar</button>
              {revisado && !revisado.aplicado && (
                <button type="button" disabled={!archivo || !revisado.guias || subir.isPending} onClick={() => archivo && subir.mutate({ f: archivo, aplicar: true })}
                  className="rounded bg-primary px-4 py-1.5 text-sm text-white disabled:opacity-50">
                  Registrar {guias(revisado.guias)} como {clase === "E" ? "entrega" : "devolución"}
                </button>
              )}
            </div>
            {errorArchivo && <p role="alert" className="text-sm text-red-700">{errorArchivo}</p>}
            {revisado && (
              <div role="status" className="space-y-1 text-sm">
                <p className={revisado.aplicado ? "font-medium text-green-800" : "font-medium"}>
                  {revisado.aplicado ? `Listo: ${guias(revisado.guias)} en el lote ${lote}.` : `Se registrarían ${guias(revisado.guias)}. Todavía no se ha guardado nada.`}
                </p>
                {revisado.sin_codigo > 0 && <p className="text-amber-800">Imágenes sin código leído: {n(revisado.sin_codigo)}. Lee esas guías con la pistola.</p>}
                {revisado.repetidas > 0 && <p className="text-gray-600">Repetidas en el archivo: {n(revisado.repetidas)}.</p>}
                {([["No existen", revisado.no_existen], ["Son del SCO, se registran allá", revisado.del_sco],
                   ["Ya estaban entregadas o devueltas", revisado.ya_cerradas], ["Sin mensajero: escríbelo arriba", revisado.sin_mensajero]] as const)
                  .filter(([, s]) => s.length > 0).map(([t, s]) => (
                    <details key={t} className="text-amber-800"><summary>{t}: {n(s.length)}</summary>
                      <p className="max-h-32 overflow-auto break-words font-mono text-xs">{s.join(" ")}</p></details>
                  ))}
              </div>
            )}
          </section>

          <section className="space-y-2 rounded-lg border bg-white p-4">
            <h2 className="font-semibold">Lo último que se registró</h2>
            {aviso && <p role="status" className={`text-sm ${aviso.ok ? "text-green-800" : "text-red-700"}`}>{aviso.texto}</p>}
            <ul className="max-h-96 divide-y overflow-auto text-sm">
              {(movimientos.data ?? []).map((m) => (
                <li key={m.grupo} className="flex flex-wrap items-center gap-x-3 py-1.5">
                  <span className="text-gray-500">{new Date(m.creado_en).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</span>
                  <span className="font-mono">{m.guias === 1 ? m.serial : guias(m.guias)}</span>
                  <span>{m.estado === "devuelta" ? `devuelta · ${m.motivo}` : m.estado}</span>
                  {m.lote && <span>lote {m.lote}</span>}
                  <span className="text-gray-500">{m.usuario}</span>
                  {m.deshecho ? <span className="text-gray-500">deshecho</span> : (
                    <button type="button" disabled={deshacer.isPending} className="text-red-700 underline disabled:opacity-50"
                      onClick={() => { if (confirm(`¿Deshacer ${m.guias === 1 ? `la guía ${m.serial}` : guias(m.guias)}?`)) deshacer.mutate(m.grupo); }}>Deshacer</button>
                  )}
                </li>
              ))}
              {movimientos.data?.length === 0 && <li className="py-2 text-gray-500">Nada en los últimos tres días.</li>}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
