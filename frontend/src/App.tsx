import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useAuthStore } from "@/store/authStore";
import { AppShell } from "@/components/layout/AppShell";
import { Login } from "@/pages/Login";
import { CambiarClavePage } from "@/pages/CambiarClavePage";
import { AvisoClave } from "@/components/AvisoClave";
import { Inactividad } from "@/components/Inactividad";
import { Forbidden } from "@/pages/Forbidden";
import { ClientesPage } from "@/pages/clientes/ClientesPage";
import { ClienteDetailPage } from "@/pages/clientes/ClienteDetailPage";
import { PersonalPage } from "@/pages/personal/PersonalPage";
import { OrdenesPage } from "@/pages/ordenes/OrdenesPage";
import { CargaMasivaPage } from "@/pages/ordenes/CargaMasivaPage";
import { ResumenPage } from "@/pages/facturacion/ResumenPage";
import { FacturasEmitidasPage } from "@/pages/facturacion/FacturasEmitidasPage";
import { PlanillasPage } from "@/pages/planillas/PlanillasPage";
import { DetalleGestionesPage } from "@/pages/gestiones/DetalleGestionesPage";
import { ReportesPage } from "@/pages/reportes/ReportesPage";
import { GastosPage } from "@/pages/gastos/GastosPage";
import { NominaPage } from "@/pages/nomina/NominaPage";
import { LaboresPage } from "@/pages/labores/LaboresPage";
import { FlujoCajaPage } from "@/pages/flujo/FlujoCajaPage";
import { FacturasRecibidasPage } from "@/pages/facturacion/FacturasRecibidasPage";
import { CuentasCobrarPage } from "@/pages/facturacion/CuentasCobrarPage";
import { CuentasPagarPage } from "@/pages/facturacion/CuentasPagarPage";
import { LiquidacionesPage } from "@/pages/pagos/LiquidacionesPage";
import { FacturasTransportePage } from "@/pages/transporte/FacturasTransportePage";
import { PagosCiudadesPage } from "@/pages/pagos-ciudades/PagosCiudadesPage";
import { BuscarPaquetePage } from "@/pages/buscar/BuscarPaquetePage";
import { ImagenesPage } from "@/pages/imagenes/ImagenesPage";
import { AjusteDireccionesPage } from "@/pages/direcciones/AjusteDireccionesPage";
import { PendientesEntregaPage } from "@/pages/pendientes-entrega/PendientesEntregaPage";
import { PaquetesEstancadosPage } from "@/pages/paquetes-estancados/PaquetesEstancadosPage";
import { TiempoEntregaPage } from "@/pages/tiempo-entrega/TiempoEntregaPage";
import { ConsultaOrdenesPage } from "@/pages/consulta-ordenes/ConsultaOrdenesPage";
import { CajoneraPage } from "@/pages/cajonera/CajoneraPage";
import { EscaneoGuiasPage } from "@/pages/escaneo-guias/EscaneoGuiasPage";
import { IngresoOrdenesPage } from "@/pages/ingreso-ordenes/IngresoOrdenesPage";
import { DevolucionesPage } from "@/pages/devoluciones/DevolucionesPage";
import { EscaneoDevolucionesPage } from "@/pages/devoluciones/EscaneoDevolucionesPage";
import { EscaneoCarrytPage } from "@/pages/carryt/EscaneoCarrytPage";
import { EscaneoOffloadPage } from "@/pages/imile/EscaneoOffloadPage";
import { EscaneoTulasPage } from "@/pages/paquetes/EscaneoTulasPage";
import { SubirDespachoPage } from "@/pages/paquetes/SubirDespachoPage";
import { VerZonasPage } from "@/pages/paquetes/VerZonasPage";
import { AsignacionZonasPage } from "@/pages/paquetes/AsignacionZonasPage";
import { ConsultarPaquetePage } from "@/pages/paquetes/ConsultarPaquetePage";
import { UsuariosRolesPage } from "@/pages/admin/UsuariosRolesPage";
import { GeocercasPage } from "@/pages/geocercas/GeocercasPage";
import { GenerarDatPage } from "@/pages/generar-dat/GenerarDatPage";
import { Placeholder } from "@/pages/Placeholder";
import { AlDia } from "@/components/AlDia";

// Aparte del bundle principal: con esta página adentro, Safari de iPhone dejó de abrir la app
// (pantalla en blanco desde el despliegue del PR #57). Solo se descarga al entrar a /seguimiento.
const SeguimientoPage = lazy(() =>
  import("@/pages/seguimiento/SeguimientoPage").then((m) => ({ default: m.SeguimientoPage })),
);

const qc = new QueryClient({
  defaultOptions: { queries: { retry: 1, staleTime: 30_000 } },
});

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const sesion = useAuthStore((s) => s.sesion);
  const debeCambiarClave = useAuthStore((s) => s.debeCambiarClave);
  if (!sesion) return <Navigate to="/login" replace />;
  if (debeCambiarClave) return <Navigate to="/cambiar-clave" replace />;
  return <>{children}</>;
}

function PageGuard({ pageKey, children }: { pageKey: string | string[]; children: React.ReactNode }) {
  const role = useAuthStore((s) => s.role);
  const pageKeys = useAuthStore((s) => s.pageKeys);
  const keys = Array.isArray(pageKey) ? pageKey : [pageKey];
  const allowed = role === "administrador" || keys.some((k) => pageKeys.includes(k));
  return allowed ? <>{children}</> : <Navigate to="/sin-permiso" replace />;
}

function AdminOnlyRoute({ children }: { children: React.ReactNode }) {
  const role = useAuthStore((s) => s.role);
  return role === "administrador" ? <>{children}</> : <Navigate to="/sin-permiso" replace />;
}

export default function App() {
  return (
    <QueryClientProvider client={qc}>
      <BrowserRouter>
        <AlDia />
        <AvisoClave />
        <Inactividad />
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/cambiar-clave" element={<CambiarClavePage />} />
          {/* Paso 2.7: pública, se abre con el QR del día (sin iniciar sesión) */}
          <Route path="/ver-zonas/:token" element={<VerZonasPage />} />
          <Route
            path="/escaneo-carryt"
            element={
              <ProtectedRoute>
                <PageGuard pageKey="escaneo_carryt">
                  <EscaneoCarrytPage />
                </PageGuard>
              </ProtectedRoute>
            }
          />
          <Route
            path="/imile-offload-scan"
            element={
              <ProtectedRoute>
                <PageGuard pageKey="imile_offload_scan">
                  <EscaneoOffloadPage />
                </PageGuard>
              </ProtectedRoute>
            }
          />
          <Route
            path="/subir-despacho"
            element={
              <ProtectedRoute>
                <PageGuard pageKey="paquetes_despacho">
                  <SubirDespachoPage />
                </PageGuard>
              </ProtectedRoute>
            }
          />
          <Route
            path="/escaneo-tulas"
            element={
              <ProtectedRoute>
                <PageGuard pageKey="escaneo_tulas">
                  <EscaneoTulasPage />
                </PageGuard>
              </ProtectedRoute>
            }
          />
          <Route
            path="/asignacion-zonas"
            element={
              <ProtectedRoute>
                <PageGuard pageKey="asignacion_zonas">
                  <AsignacionZonasPage />
                </PageGuard>
              </ProtectedRoute>
            }
          />
          <Route
            path="/consultar-paquete"
            element={
              <ProtectedRoute>
                <PageGuard pageKey={["paquetes_despacho", "escaneo_tulas", "asignacion_zonas"]}>
                  <ConsultarPaquetePage />
                </PageGuard>
              </ProtectedRoute>
            }
          />
          <Route
            path="/escaneo-devoluciones"
            element={
              <ProtectedRoute>
                <PageGuard pageKey="devoluciones_scan">
                  <EscaneoDevolucionesPage />
                </PageGuard>
              </ProtectedRoute>
            }
          />
          <Route
            element={
              <ProtectedRoute>
                <AppShell />
              </ProtectedRoute>
            }
          >
            <Route index element={<Navigate to="/clientes" replace />} />
            <Route path="/sin-permiso" element={<Forbidden />} />
            <Route path="/clientes" element={<PageGuard pageKey="clientes"><ClientesPage /></PageGuard>} />
            <Route path="/clientes/:id" element={<PageGuard pageKey="clientes"><ClienteDetailPage /></PageGuard>} />
            <Route path="/personal" element={<PageGuard pageKey="personal"><PersonalPage /></PageGuard>} />
            <Route path="/ordenes" element={<PageGuard pageKey="ordenes"><OrdenesPage /></PageGuard>} />
            <Route path="/ordenes/carga-masiva" element={<PageGuard pageKey="ordenes"><CargaMasivaPage /></PageGuard>} />
            <Route path="/facturacion" element={<PageGuard pageKey="facturacion_resumen"><ResumenPage /></PageGuard>} />
            <Route path="/facturacion/emitidas" element={<PageGuard pageKey="facturacion_emitidas"><FacturasEmitidasPage /></PageGuard>} />
            <Route path="/facturacion/recibidas" element={<PageGuard pageKey="facturacion_recibidas"><FacturasRecibidasPage /></PageGuard>} />
            <Route path="/facturacion/cobrar" element={<PageGuard pageKey="facturacion_cxc"><CuentasCobrarPage /></PageGuard>} />
            <Route path="/facturacion/pagar" element={<PageGuard pageKey="facturacion_cxp"><CuentasPagarPage /></PageGuard>} />
            <Route path="/reportes" element={<PageGuard pageKey="reportes"><ReportesPage /></PageGuard>} />
            <Route path="/labores" element={<PageGuard pageKey="labores"><LaboresPage /></PageGuard>} />
            <Route path="/pagos-mensajeros" element={<PageGuard pageKey="pagos_mensajeros"><LiquidacionesPage /></PageGuard>} />
            <Route path="/facturas-transporte" element={<PageGuard pageKey="facturas_transporte"><FacturasTransportePage /></PageGuard>} />
            <Route path="/pagos-ciudades" element={<PageGuard pageKey="pagos_ciudades"><PagosCiudadesPage /></PageGuard>} />
            <Route path="/gastos" element={<PageGuard pageKey="gastos"><GastosPage /></PageGuard>} />
            <Route path="/flujo-caja" element={<PageGuard pageKey="flujo_caja"><FlujoCajaPage /></PageGuard>} />
            <Route path="/nomina" element={<PageGuard pageKey="nomina"><NominaPage /></PageGuard>} />
            <Route path="/gestiones" element={<PageGuard pageKey="gestiones"><DetalleGestionesPage /></PageGuard>} />
            <Route path="/planillas" element={<PageGuard pageKey="planillas"><PlanillasPage /></PageGuard>} />
            <Route path="/buscar" element={<PageGuard pageKey="buscar"><BuscarPaquetePage /></PageGuard>} />
            <Route path="/imagenes" element={<PageGuard pageKey="imagenes"><ImagenesPage /></PageGuard>} />
            <Route path="/direcciones" element={<PageGuard pageKey="direcciones"><AjusteDireccionesPage /></PageGuard>} />
            <Route path="/pendientes-entrega" element={<PageGuard pageKey="pendientes_entrega"><PendientesEntregaPage /></PageGuard>} />
            <Route path="/paquetes-estancados" element={<PageGuard pageKey="paquetes_estancados"><PaquetesEstancadosPage /></PageGuard>} />
            <Route path="/tiempo-entrega" element={<PageGuard pageKey="tiempo_entrega"><TiempoEntregaPage /></PageGuard>} />
            <Route path="/cajonera" element={<PageGuard pageKey="cajonera"><CajoneraPage /></PageGuard>} />
            <Route path="/escaneo-guias" element={<PageGuard pageKey="escaneo_guias"><EscaneoGuiasPage /></PageGuard>} />
            <Route path="/ingreso-ordenes" element={<PageGuard pageKey="ingreso_ordenes"><IngresoOrdenesPage /></PageGuard>} />
            <Route path="/consulta-ordenes" element={<PageGuard pageKey="consulta_ordenes"><ConsultaOrdenesPage /></PageGuard>} />
            <Route path="/seguimiento" element={<PageGuard pageKey="seguimiento_tareas"><Suspense fallback={<p className="p-6 text-sm text-gray-500">Cargando...</p>}><SeguimientoPage /></Suspense></PageGuard>} />
            <Route path="/devoluciones" element={<PageGuard pageKey="devoluciones"><DevolucionesPage /></PageGuard>} />
            <Route path="/geocercas" element={<PageGuard pageKey="geocercas"><GeocercasPage /></PageGuard>} />
            <Route path="/generar-dat" element={<PageGuard pageKey="generar_dat"><GenerarDatPage /></PageGuard>} />
            <Route path="/admin/usuarios-roles" element={<AdminOnlyRoute><UsuariosRolesPage /></AdminOnlyRoute>} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
