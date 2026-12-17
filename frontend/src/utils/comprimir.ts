// Un CSV más chico que esto sube rápido: no vale la pena comprimirlo
const MIN_BYTES = 1024 * 1024;

/** El CSV en gzip (`nombre.csv.gz`), para que la subida no dure más que el token de acceso
 *  (5 min): dashboard.csv baja de 40 MB a 6 MB. Los .xlsx ya vienen comprimidos. Si el
 *  navegador no puede comprimir, devuelve el archivo tal cual. */
export async function comprimirCsv(file: File): Promise<File> {
  if (!file.name.toLowerCase().endsWith(".csv") || file.size < MIN_BYTES) return file;
  if (typeof CompressionStream === "undefined") return file;
  const gz = await new Response(file.stream().pipeThrough(new CompressionStream("gzip"))).blob();
  return new File([gz], `${file.name}.gz`, { type: "application/gzip" });
}
