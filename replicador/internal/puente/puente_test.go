package puente_test

import (
	"context"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"testing"

	"github.com/jackc/pgx/v5/pgxpool"

	"servilla/replicador/internal/puente"
)

// Contra un Postgres real (REPLICADOR_TEST_DB), en un esquema propio que se borra al terminar.
func preparar(t *testing.T) (*pgxpool.Pool, string) {
	url := os.Getenv("REPLICADOR_TEST_DB")
	if url == "" {
		t.Skip("sin REPLICADOR_TEST_DB")
	}
	ctx := context.Background()
	pool, err := pgxpool.New(ctx, url)
	if err != nil {
		t.Fatal(err)
	}
	e := "puente_prueba"
	for _, q := range []string{
		"DROP SCHEMA IF EXISTS " + e + " CASCADE",
		"CREATE SCHEMA " + e,
		"CREATE TABLE " + e + ".lleva_salida (id integer PRIMARY KEY, archivo text NOT NULL," +
			" creado_en timestamptz NOT NULL DEFAULT now(), entregado_en timestamptz)",
		"CREATE TABLE " + e + ".lleva_resultado (id integer PRIMARY KEY, linea text NOT NULL," +
			" leido_en timestamptz NOT NULL DEFAULT now())",
		"CREATE TABLE " + e + ".latido (clave text PRIMARY KEY, valor text NOT NULL," +
			" visto_en timestamptz NOT NULL, leido_en timestamptz NOT NULL)",
		"CREATE EXTENSION IF NOT EXISTS pgcrypto",
		"CREATE TABLE " + e + ".orden_salida (id integer PRIMARY KEY, archivo_c bytea," +
			" creado_en timestamptz NOT NULL DEFAULT now(), entregado_en timestamptz)",
		"CREATE TABLE " + e + ".orden_resultado (id integer PRIMARY KEY, linea text NOT NULL," +
			" leido_en timestamptz NOT NULL DEFAULT now())",
		"CREATE TABLE " + e + ".arrastre_salida (id integer PRIMARY KEY, archivo_c bytea," +
			" creado_en timestamptz NOT NULL DEFAULT now(), entregado_en timestamptz)",
		"CREATE TABLE " + e + ".arrastre_resultado (id integer PRIMARY KEY, linea text NOT NULL," +
			" leido_en timestamptz NOT NULL DEFAULT now())",
		"CREATE TABLE " + e + ".ciudad_salida (id integer PRIMARY KEY, archivo text NOT NULL," +
			" creado_en timestamptz NOT NULL DEFAULT now(), entregado_en timestamptz)",
		"CREATE TABLE " + e + ".ciudad_resultado (id integer PRIMARY KEY, linea text NOT NULL," +
			" leido_en timestamptz NOT NULL DEFAULT now())",
	} {
		if _, err := pool.Exec(ctx, q); err != nil {
			t.Fatal(err)
		}
	}
	t.Cleanup(func() {
		_, _ = pool.Exec(context.Background(), "DROP SCHEMA IF EXISTS "+e+" CASCADE")
		pool.Close()
	})
	return pool, e
}

func TestPuente(t *testing.T) {
	pool, esquema := preparar(t)
	ctx := context.Background()
	dir := t.TempDir()
	p := puente.Puente{Carpeta: puente.Local{Dir: dir}, Pool: pool, Esquema: esquema,
		Log: slog.New(slog.NewTextHandler(io.Discard, nil))}
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	exec("INSERT INTO " + esquema + ".lleva_salida (id, archivo) VALUES (1, 'uno'), (2, 'dos'), (3, 'tres')")
	// El 3 ya lo había aplicado el SCO (quedó .apl): no se vuelve a subir.
	os.WriteFile(filepath.Join(dir, "ll000003.apl"), []byte("tres"), 0o644)
	// El 2 quedó a medias en una subida anterior: se sube igual.
	os.WriteFile(filepath.Join(dir, "ll000002.tx_"), []byte("d"), 0o644)

	r, err := p.Ciclo(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if puente.Base(123) != "ll000123" || len(puente.Base(999999)) != 8 {
		t.Fatalf("nombre base: %s", puente.Base(123))
	}
	if r.Subidos != 2 {
		t.Fatalf("subidos = %d, esperaba 2", r.Subidos)
	}
	for id, want := range map[string]string{"ll000001.txt": "uno", "ll000002.txt": "dos"} {
		b, err := os.ReadFile(filepath.Join(dir, id))
		if err != nil || string(b) != want {
			t.Fatalf("%s = %q, %v", id, b, err)
		}
	}
	if _, err := os.Stat(filepath.Join(dir, "ll000003.txt")); err == nil {
		t.Fatal("el 3 no se debía subir")
	}
	var pendientes int
	pool.QueryRow(ctx, "SELECT count(*) FROM "+esquema+".lleva_salida WHERE entregado_en IS NULL").Scan(&pendientes)
	if pendientes != 0 {
		t.Fatalf("quedaron %d sin marcar", pendientes)
	}

	// El aplicador del SCO deja resultados y latido
	os.WriteFile(filepath.Join(dir, "ll000001.res"), []byte("OK|412345|10|2|Planilla aplicada\r\n"), 0o644)
	os.WriteFile(filepath.Join(dir, "ll000099.res"), []byte("OK|1|1|0|de otro"), 0o644) // no es de este ERP
	os.WriteFile(filepath.Join(dir, "vivo.txt"), []byte("20261210 12:00:00"), 0o644)
	if r, err = p.Ciclo(ctx); err != nil {
		t.Fatal(err)
	}
	if r.Subidos != 0 || r.Resultados != 1 || r.Latido != "20261210 12:00:00" {
		t.Fatalf("segundo ciclo: %+v", r)
	}
	var linea string
	pool.QueryRow(ctx, "SELECT linea FROM "+esquema+".lleva_resultado WHERE id = 1").Scan(&linea)
	if linea != "OK|412345|10|2|Planilla aplicada" {
		t.Fatalf("linea = %q", linea)
	}

	// Latido: visto_en solo cambia si cambia el contenido
	var v1, v2 string
	pool.QueryRow(ctx, "SELECT visto_en::text FROM "+esquema+".latido").Scan(&v1)
	if _, err = p.Ciclo(ctx); err != nil {
		t.Fatal(err)
	}
	pool.QueryRow(ctx, "SELECT visto_en::text FROM "+esquema+".latido").Scan(&v2)
	if v1 != v2 {
		t.Fatal("visto_en cambió sin cambiar el latido")
	}
	os.WriteFile(filepath.Join(dir, "vivo.txt"), []byte("20261210 12:00:20"), 0o644)
	if _, err = p.Ciclo(ctx); err != nil {
		t.Fatal(err)
	}
	pool.QueryRow(ctx, "SELECT visto_en::text FROM "+esquema+".latido").Scan(&v2)
	if v1 == v2 {
		t.Fatal("visto_en no cambió con un latido nuevo")
	}
}

func TestOrdenes(t *testing.T) {
	pool, esquema := preparar(t)
	ctx := context.Background()
	dir := t.TempDir()
	const llave = "llave-inventada-solo-para-la-prueba-0001"
	p := puente.Puente{Carpeta: puente.Local{Dir: dir}, Pool: pool, Esquema: esquema,
		Log: slog.New(slog.NewTextHandler(io.Discard, nil))}
	exec := func(q string, args ...any) {
		t.Helper()
		if _, err := pool.Exec(ctx, q, args...); err != nil {
			t.Fatal(err)
		}
	}
	// "PEÑA" en Windows-1252: los bytes llegan al SCO sin cambios. Mismo id que una planilla.
	contenido := []byte("PE\xd1A\r\n")
	exec("INSERT INTO "+esquema+".orden_salida (id, archivo_c) VALUES (1, pgp_sym_encrypt_bytea($1, $2)), (2, NULL)",
		contenido, llave)
	exec("INSERT INTO " + esquema + ".lleva_salida (id, archivo) VALUES (1, 'planilla')")

	// Sin llave: solo planillas.
	r, err := p.Ciclo(ctx)
	if err != nil || r.Subidos != 1 || r.OrdenesSubidas != 0 {
		t.Fatalf("sin llave: %+v, %v", r, err)
	}
	// Llave equivocada: error, y la orden sigue pendiente.
	p.LlaveOrdenes = "otra-llave-inventada-que-no-corresponde"
	if _, err = p.Ciclo(ctx); err == nil {
		t.Fatal("con otra llave debía fallar")
	}
	p.LlaveOrdenes = llave
	if r, err = p.Ciclo(ctx); err != nil || r.OrdenesSubidas != 1 {
		t.Fatalf("con llave: %+v, %v", r, err)
	}
	if b, err := os.ReadFile(filepath.Join(dir, "or000001.txt")); err != nil || string(b) != string(contenido) {
		t.Fatalf("or000001.txt = %q, %v", b, err)
	}

	os.WriteFile(filepath.Join(dir, "or000001.res"), []byte("OK|124033|29|1|2|\r\n"), 0o644)
	if r, err = p.Ciclo(ctx); err != nil || r.OrdenesResultados != 1 || r.Resultados != 0 {
		t.Fatalf("resultado: %+v, %v", r, err)
	}
	var linea string
	pool.QueryRow(ctx, "SELECT linea FROM "+esquema+".orden_resultado WHERE id = 1").Scan(&linea)
	if linea != "OK|124033|29|1|2|" {
		t.Fatalf("linea = %q", linea)
	}
}

func TestArrastre(t *testing.T) {
	pool, esquema := preparar(t)
	ctx := context.Background()
	dir := t.TempDir()
	const llave = "llave-inventada-solo-para-la-prueba-0001"
	avisos := 0
	p := puente.Puente{Carpeta: puente.Local{Dir: dir}, Pool: pool, Esquema: esquema, LlaveOrdenes: llave,
		AlTerminar: func() { avisos++ }, Log: slog.New(slog.NewTextHandler(io.Discard, nil))}
	if _, err := pool.Exec(ctx, "INSERT INTO "+esquema+
		".arrastre_salida (id, archivo_c) VALUES (7, pgp_sym_encrypt_bytea('numeros', $1))", llave); err != nil {
		t.Fatal(err)
	}
	r, err := p.Ciclo(ctx)
	if err != nil || r.ArrastresSubidos != 1 || avisos != 0 {
		t.Fatalf("subida: %+v, %v, avisos %d", r, err, avisos)
	}
	if b, err := os.ReadFile(filepath.Join(dir, "ar000007.txt")); err != nil || string(b) != "numeros" {
		t.Fatalf("ar000007.txt = %q, %v", b, err)
	}
	os.WriteFile(filepath.Join(dir, "ar000007.res"), []byte("OK|124036|1|0|0|\n"), 0o644)
	for range 2 { // el segundo ciclo ya no lo cuenta
		if r, err = p.Ciclo(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if r.ArrastresResultados != 0 || avisos != 1 {
		t.Fatalf("resultado: %+v, avisos %d", r, avisos)
	}
}

func TestCiudades(t *testing.T) {
	pool, esquema := preparar(t)
	ctx := context.Background()
	dir := t.TempDir()
	avisos := 0
	// Sin llave de órdenes: las planillas de ciudades van igual.
	p := puente.Puente{Carpeta: puente.Local{Dir: dir}, Pool: pool, Esquema: esquema,
		AlTerminar: func() { avisos++ }, Log: slog.New(slog.NewTextHandler(io.Discard, nil))}
	if _, err := pool.Exec(ctx, "INSERT INTO "+esquema+".ciudad_salida (id, archivo) VALUES (4, 'fis'), (5, 'otra')"); err != nil {
		t.Fatal(err)
	}
	os.WriteFile(filepath.Join(dir, "ci000005.apl"), []byte("otra"), 0o644) // ya la tomó el SCO
	r, err := p.Ciclo(ctx)
	if err != nil || r.CiudadesSubidas != 1 || avisos != 0 {
		t.Fatalf("subida: %+v, %v, avisos %d", r, err, avisos)
	}
	if b, err := os.ReadFile(filepath.Join(dir, "ci000004.txt")); err != nil || string(b) != "fis" {
		t.Fatalf("ci000004.txt = %q, %v", b, err)
	}
	if _, err := os.Stat(filepath.Join(dir, "ci000005.txt")); err == nil {
		t.Fatal("la 5 no se debía subir")
	}
	os.WriteFile(filepath.Join(dir, "ci000004.res"), []byte("OK|351900|1|0|0|Planilla creada\r\n"), 0o644)
	for range 2 {
		if _, err = p.Ciclo(ctx); err != nil {
			t.Fatal(err)
		}
	}
	var linea string
	pool.QueryRow(ctx, "SELECT linea FROM "+esquema+".ciudad_resultado WHERE id = 4").Scan(&linea)
	if linea != "OK|351900|1|0|0|Planilla creada" || avisos != 1 {
		t.Fatalf("resultado %q, avisos %d", linea, avisos)
	}

	// Si faltan sus tablas, las planillas-lleva siguen
	if _, err := pool.Exec(ctx, "DROP TABLE "+esquema+".ciudad_salida; INSERT INTO "+esquema+
		".lleva_salida (id, archivo) VALUES (9, 'x')"); err != nil {
		t.Fatal(err)
	}
	if r, err = p.Ciclo(ctx); err != nil || r.Subidos != 1 {
		t.Fatalf("sin tablas de ciudades: %+v, %v", r, err)
	}
}
