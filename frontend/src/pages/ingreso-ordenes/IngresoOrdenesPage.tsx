import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, CheckCircle2, Loader2, Plus, Send, Upload } from "lucide-react";
import { errorDe, ingresoOrdenesApi, type Destino, type GuiaRevisada, type OrdenGuias, type Revision } from "@/api/ingresoOrdenes";
import { DESTINOS, input } from "./campos";
import { Historial } from "./Historial";
import { ImprimirGuias } from "./ImprimirGuias";
import { LayoutEditor } from "./LayoutEditor";
import { TablaGuias } from "./TablaGuias";

const VACIA = { numero: "", entidad: "", servicio: "", cod_ser: "", comentario: "", f_radica: "", f_vence: "", nro_guia: "", ordenar_por: "" as OrdenGuias | "" };
type Origen = Pick<Revision, "archivo_nombre" | "archivo_sha256" | "ya_ingresado_en">;

/**
 * Reemplaza ordene1 + subirord / subirbcs / subir51 del SCO. El ERP revisa y envía; el SCO escribe la
 * orden y las guías, salvo las directas (ESCRITURA_DIRECTA), que las escribe el ERP. El número es el del cuaderno.
 */
export function IngresoOrdenesPage() {
  const qc = useQueryClient();
  const [o, setO] = useState(VACIA);
  const [modo, setModo] = useState<"archivo" | "manual">("archivo");
  const [layoutId, setLayoutId] = useState<number | null>(null);
  const [destinoManual, setDestinoManual] = useState<Destino>("general");
  const [editor, setEditor] = useState<"nuevo" | "editar" | null>(null);
  const [guias, setGuias] = useState<GuiaRevisada[]>([]);
  const [origen, setOrigen] = useState<Origen | null>(null);
  const [editando, setEditando] = useState<GuiaRevisada | null>(null);
  const [destinoGuias, setDestinoGuias] = useState<Destino>("general");
  const [error, setError] = useState("");
  const [errorNumero, setErrorNumero] = useState("");
  const [enviada, setEnviada] = useState("");
  const [piloto, setPiloto] = useState(false);

  const opciones = useQuery({ queryKey: ["ingreso-ordenes-opciones"], queryFn: ingresoOrdenesApi.opciones });
  const op = opciones.data;
  const layout = op?.layouts.find((l) => l.id === layoutId) ?? null;
  const directa = op?.directa === "si" || (op?.directa === "piloto" && piloto && destinoGuias === "serial_cliente");
  const f_radica = o.f_radica || op?.f_radica || "";

  function recibir(r: Revision, destino: Destino) {
    setGuias(r.guias);
    setDestinoGuias(destino);
    setEditando(null);
  }
  const leer = useMutation({
    mutationFn: (archivo: File) => ingresoOrdenesApi.leer(archivo, layout!.id, o.entidad.trim(), o.servicio.trim()),
    onMutate: () => { setError(""); setEnviada(""); },
    onSuccess: (r) => { recibir(r, layout!.destino); setOrigen(r); },
    onError: (e) => setError(errorDe(e, "No se pudo leer el archivo")),
  });
  const revisar = useMutation({
    mutationFn: (v: { filas: GuiaRevisada[]; destino: Destino }) =>
      ingresoOrdenesApi.revisar({ ...v, entidad: o.entidad.trim(), servicio: o.servicio.trim() }),
    onMutate: () => { setError(""); setEnviada(""); },
    onSuccess: (r, v) => recibir(r, v.destino),
    onError: (e) => setError(errorDe(e, "No se pudo revisar")),
  });
  const comprobar = useMutation({
    mutationFn: (n: number) => ingresoOrdenesApi.numeroLibre(n),
    onMutate: () => setErrorNumero(""),
    onError: (e) => setErrorNumero(errorDe(e, "")),
  });
  const enviar = useMutation({
    mutationFn: () => ingresoOrdenesApi.crear({
      numero: Number(o.numero), destino: destinoGuias, entidad: o.entidad.trim(), servicio: o.servicio.trim(),
      cod_ser: o.cod_ser.trim(), comentario: o.comentario.trim(), f_radica, f_vence: o.f_vence,
      nro_guia: Number(o.nro_guia || 0), ordenar_por: o.ordenar_por as OrdenGuias, archivo_nombre: origen?.archivo_nombre ?? null,
      archivo_sha256: origen?.archivo_sha256 ?? null, directa, filas: guias,
    }),
    onMutate: () => setError(""),
    onSuccess: (r) => {
      const cuantas = `${r.guias.toLocaleString("es-CO")} guías`;
      setEnviada(!r.directa ? `Orden ${r.orden} enviada con ${cuantas}. Abajo aparece cuando el SCO responda.`
        : `Orden ${r.orden} ingresada con ${cuantas}.${r.por_revisar > 0
          ? ` Antes de imprimirla hay que revisar ${r.por_revisar.toLocaleString("es-CO")} devoluciones, abajo.` : " Ya se puede imprimir."}`);
      setPiloto(false);
      setGuias([]);
      setOrigen(null);
      setO(VACIA);
      qc.invalidateQueries({ queryKey: ["ingreso-ordenes"] });
      qc.invalidateQueries({ queryKey: ["ingreso-ordenes-opciones"] });
    },
    onError: (e) => setError(errorDe(e, "No se pudo enviar la orden. Mira el historial antes de intentar otra vez.")),
  });

  const ocupado = leer.isPending || revisar.isPending || enviar.isPending;
  const errores = guias.filter((g) => g.errores.length).length;
  const sinSector = guias.filter((g) => !g.cod_sec).length;
  const valor = guias.reduce((t, g) => t + g.valor, 0);
  const servicios = op?.clientes.filter((c) => c.entidad === o.entidad.trim().toUpperCase()) ?? [];

  const faltan = [
    !/^\d{1,6}$/.test(o.numero) && "número de orden", !o.entidad.trim() && "cliente", !o.servicio.trim() && "servicio",
    !o.f_vence && "fecha de vencimiento", !o.ordenar_por && "orden de las guías",
  ].filter(Boolean);

  function cambiarServicio(servicio: string) {
    const c = servicios.find((x) => x.servicio === servicio);
    setO({ ...o, servicio, cod_ser: c ? c.cod_ser : o.cod_ser });
  }
  // La tarifa depende del cliente y el servicio: si cambian, se vuelve a revisar
  function alSalirDeCliente() {
    if (guias.length && !ocupado) revisar.mutate({ filas: guias, destino: destinoGuias });
  }
  function guardarFila(g: GuiaRevisada) {
    const existe = guias.some((x) => x.numero === g.numero);
    const filas = existe ? guias.map((x) => (x.numero === g.numero ? g : x)) : [...guias, g];
    revisar.mutate({ filas, destino: guias.length ? destinoGuias : destinoManual });
  }
  function nuevaFila() {
    const numero = guias.reduce((m, g) => Math.max(m, g.numero), 0) + 1;
    setEditando({ numero, datos: {}, sector: null, errores_archivo: [], cod_sec: "", peso: 0, valor: 0, errores: [], avisos: [] });
  }
  function quitar(numero: number) {
    const filas = guias.filter((g) => g.numero !== numero);
    if (filas.length) revisar.mutate({ filas, destino: destinoGuias });
    else { setGuias([]); setOrigen(null); }
  }
  function confirmarEnvio() {
    const avisos = [
      directa && op?.directa === "piloto" && "Va directa: no se puede trabajar en el SCO.",
      sinSector && `${sinSector} guías van sin sector.`,
      origen?.ya_ingresado_en && `Este mismo archivo ya se ingresó en la orden ${origen.ya_ingresado_en}.`,
    ].filter(Boolean).join("\n");
    if (confirm(`¿Enviar la orden ${o.numero} de ${o.entidad.trim()} con ${guias.length} guías, ${o.ordenar_por === "sector" ? "ordenadas por sector (el número final se pone al imprimir, después del arrastre)" : "en el orden en que llegaron"}?${avisos ? `\n\n${avisos}` : ""}`)) enviar.mutate();
  }

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold">Ingreso de Órdenes</h1>
        <p className="text-sm text-gray-500">{op?.directa === "si" ? "Crea la orden con sus guías y les pone el serial."
          : "Crea la orden con sus guías y la envía al SCO, que les pone el serial."}</p>
      </div>
      {opciones.isError && <p className="text-sm text-red-700">{errorDe(opciones.error, "No se pudieron cargar los clientes y formatos.")}</p>}
      {op?.prueba && (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          <b>Modo prueba:</b> el SCO escribe en una copia. Estas órdenes no quedan en los datos reales.
        </p>
      )}
      {op && op.directa !== "si" && !op.aplicador_activo && (
        <p className="rounded border border-red-300 bg-red-50 px-3 py-2 text-sm text-red-800">
          El programa del SCO que recibe las órdenes está detenido. Lo que envíes queda en cola hasta que vuelva.
        </p>
      )}

      <section className="space-y-2 rounded-lg border bg-white p-4">
        <h2 className="font-semibold">1. Orden</h2>
        <div className="flex flex-wrap items-start gap-3">
          <label className="text-xs text-gray-600">Número (del cuaderno)
            <input className={`${input} block w-32 font-mono ${errorNumero ? "border-red-500" : ""}`} inputMode="numeric" maxLength={6}
              value={o.numero} placeholder={op?.siguiente ? `¿${op.siguiente}?` : ""}
              onChange={(e) => { setErrorNumero(""); setO({ ...o, numero: e.target.value.replace(/\D/g, "") }); }}
              onBlur={() => { if (Number(o.numero) > 0) comprobar.mutate(Number(o.numero)); }} />
          </label>
          <label className="text-xs text-gray-600">Cliente
            <input className={`${input} block w-64`} list="clientes-sco" value={o.entidad} maxLength={25}
              onChange={(e) => setO({ ...o, entidad: e.target.value.toUpperCase() })} onBlur={alSalirDeCliente} />
            <datalist id="clientes-sco">{[...new Set(op?.clientes.map((c) => c.entidad))].map((x) => <option key={x} value={x} />)}</datalist>
          </label>
          <label className="text-xs text-gray-600">Servicio
            <input className={`${input} block w-44`} list="servicios-sco" value={o.servicio} maxLength={15}
              onChange={(e) => cambiarServicio(e.target.value.toUpperCase())} onBlur={alSalirDeCliente} />
            <datalist id="servicios-sco">{[...new Set(servicios.map((c) => c.servicio))].map((x) => <option key={x} value={x} />)}</datalist>
          </label>
          <label className="text-xs text-gray-600">Código de servicio
            <input className={`${input} block w-24`} value={o.cod_ser} maxLength={4} onChange={(e) => setO({ ...o, cod_ser: e.target.value })} />
          </label>
          <label className="text-xs text-gray-600">Comentario
            <input className={`${input} block w-48`} value={o.comentario} maxLength={20} onChange={(e) => setO({ ...o, comentario: e.target.value })} />
          </label>
          <label className="text-xs text-gray-600">Radicación
            <input type="date" className={`${input} block`} value={f_radica} onChange={(e) => setO({ ...o, f_radica: e.target.value })} />
          </label>
          <label className="text-xs text-gray-600">Vencimiento
            <input type="date" className={`${input} block`} min={f_radica} value={o.f_vence} onChange={(e) => setO({ ...o, f_vence: e.target.value })} />
          </label>
          <label className="text-xs text-gray-600">Guía de transporte
            <input className={`${input} block w-32`} inputMode="numeric" maxLength={6} value={o.nro_guia} placeholder="la de la orden"
              onChange={(e) => setO({ ...o, nro_guia: e.target.value.replace(/\D/g, "") })} />
          </label>
          <label className="text-xs text-gray-600">Orden de las guías
            <select className={`${input} block w-52`} value={o.ordenar_por}
              onChange={(e) => setO({ ...o, ordenar_por: e.target.value as OrdenGuias | "" })}>
              <option value="">Elige una opción</option>
              <option value="archivo">Como llegó la base</option>
              <option value="sector">Por sector</option>
            </select>
          </label>
        </div>
        {errorNumero && <p className="flex items-center gap-2 text-sm text-red-700"><AlertCircle size={16} /> {errorNumero}</p>}
      </section>

      <section className="space-y-3 rounded-lg border bg-white p-4">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="font-semibold">2. Destinatarios</h2>
          {([["archivo", "Subir archivo"], ["manual", "Digitar"]] as const).map(([k, label]) => (
            <label key={k} className="flex items-center gap-1.5 text-sm">
              <input type="radio" checked={modo === k} onChange={() => setModo(k)} /> {label}
            </label>
          ))}
        </div>
        {modo === "archivo" ? (
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs text-gray-600">Formato del archivo
              <select className={`${input} block w-72`} value={layoutId ?? ""} onChange={(e) => setLayoutId(Number(e.target.value) || null)}>
                <option value="">Elige el cliente o formato</option>
                {op?.layouts.map((l) => <option key={l.id} value={l.id}>{l.nombre}</option>)}
              </select>
            </label>
            <label className={`flex items-center gap-1.5 rounded bg-primary px-3 py-1.5 text-sm text-white ${!layout || ocupado ? "opacity-50" : "cursor-pointer"}`}>
              {leer.isPending ? <Loader2 size={16} className="animate-spin" /> : <Upload size={16} />} Elegir archivo
              <input type="file" accept=".xlsx,.xls,.csv,.txt" className="sr-only" disabled={!layout || ocupado}
                onChange={(e) => { const a = e.target.files?.[0]; e.target.value = ""; if (a) leer.mutate(a); }} />
            </label>
            <button type="button" onClick={() => setEditor("nuevo")} className="py-1.5 text-sm text-primary underline">Formato nuevo</button>
            {layout && <button type="button" onClick={() => setEditor("editar")} className="py-1.5 text-sm text-primary underline">Ver o cambiar este formato</button>}
          </div>
        ) : (
          <div className="flex flex-wrap items-end gap-3">
            <label className="text-xs text-gray-600">Tipo de orden
              <select className={`${input} block`} value={guias.length ? destinoGuias : destinoManual} disabled={guias.length > 0}
                onChange={(e) => setDestinoManual(e.target.value as Destino)}>
                {Object.entries(DESTINOS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
            </label>
            <button type="button" onClick={nuevaFila} disabled={ocupado}
              className="flex items-center gap-1.5 rounded border border-primary px-3 py-1.5 text-sm text-primary disabled:opacity-50">
              <Plus size={16} /> Agregar destinatario
            </button>
          </div>
        )}
        {editor && (
          <LayoutEditor key={editor + (layout?.id ?? "")} inicial={editor === "editar" ? layout : null} onCerrar={() => setEditor(null)}
            onGuardado={async (l) => {
              await qc.invalidateQueries({ queryKey: ["ingreso-ordenes-opciones"] });
              setLayoutId(l.id);
              setEditor(null);
            }} />
        )}
      </section>

      {error && <p role="alert" className="flex items-center gap-2 text-sm text-red-700"><AlertCircle size={16} /> {error}</p>}
      {enviada && <p role="status" className="flex items-center gap-2 text-sm text-green-800"><CheckCircle2 size={16} /> {enviada}</p>}

      {(guias.length > 0 || editando) && (
        <section className="space-y-3 rounded-lg border bg-white p-4">
          <h2 className="flex items-center gap-2 font-semibold">3. Revisión {revisar.isPending && <Loader2 size={16} className="animate-spin" />}</h2>
          {origen?.ya_ingresado_en && (
            <p className="text-sm text-amber-700">Este mismo archivo ya se ingresó en la orden {origen.ya_ingresado_en}.</p>
          )}
          <p className="text-sm text-gray-600">
            <b>{guias.length.toLocaleString("es-CO")}</b> guías · valor ${valor.toLocaleString("es-CO")}
            {sinSector > 0 && <span className="text-amber-700"> · {sinSector.toLocaleString("es-CO")} sin sector</span>}
          </p>
          <TablaGuias guias={guias} sectores={op?.sectores ?? []} ocupado={ocupado} editando={editando}
            setEditando={setEditando} onGuardar={guardarFila} onQuitar={quitar} />
          {op?.directa === "piloto" && destinoGuias === "serial_cliente" && (
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={piloto} onChange={(e) => setPiloto(e.target.checked)} />
              Ingreso directo en el ERP (piloto): esta orden no llega al SCO
            </label>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" onClick={confirmarEnvio}
              disabled={ocupado || !guias.length || errores > 0 || faltan.length > 0 || !!errorNumero}
              className="flex items-center gap-1.5 rounded bg-primary px-4 py-2 text-sm text-white disabled:opacity-50">
              {enviar.isPending ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />} Ingresar orden
            </button>
            <span className="text-sm text-gray-600">
              {errores > 0 ? `Corrige o quita ${errores.toLocaleString("es-CO")} guías con errores.`
                : faltan.length > 0 ? `Falta: ${faltan.join(", ")}.` : errorNumero ? "Revisa el número de la orden." : ""}
            </span>
          </div>
        </section>
      )}
      <Historial sectores={op?.sectores ?? []} />
      <ImprimirGuias />
    </div>
  );
}
