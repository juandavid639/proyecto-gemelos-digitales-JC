import React, { useEffect, Suspense, lazy } from "react";
import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { AuthProvider } from "./context/AuthContext";
import { useAuth } from "./context/useAuth";
import { ThemeProvider } from "./context/ThemeContext";
import { ToastProvider } from "./context/ToastContext";
import { I18nProvider } from "./context/I18nContext";
import ErrorBoundary from "./components/ui/ErrorBoundary";
import ProtectedRoute from "./components/auth/ProtectedRoute";
import LoginScreen from "./components/auth/LoginScreen";
import CesaLoader from "./components/ui/CesaLoader";
import { injectStyles } from "./styles/global";

// Lazy-loaded pages for code splitting
const RoleHome = lazy(() => import("./pages/RoleHome"));
const TeacherDashboard = lazy(() => import("./pages/TeacherDashboard"));
const StudentPortal = lazy(() => import("./pages/StudentPortal"));
const CoordinatorDashboard = lazy(() => import("./pages/CoordinatorDashboard"));
const LearningOutcomesAdmin = lazy(() => import("./pages/LearningOutcomesAdmin"));
const AdminPanel = lazy(() => import("./pages/AdminPanel"));
const InstitutionalDashboard = lazy(() => import("./pages/InstitutionalDashboard"));

// Suspense fallback — usa el loader CESA compartido
function PageLoader() {
  return <CesaLoader subtitle="Cargando página" />;
}

function AppRoutes() {
  const {
    authUser, authChecked, isDualRole, isStudent, isSuperAdmin, isInstructor,
    isCoordinatorViewer, isVicerrectoria, canSeeInstitutional,
  } = useAuth();
  // Lector de coordinación o director de programa sin curso propio como
  // profesor: su inicio es el panel (de solo lectura).
  const coordinatorOnly = isCoordinatorViewer && !isInstructor && !isSuperAdmin;
  // Vicerrectoría sin curso propio como profesor: su inicio es el tablero
  // institucional (sin datos individuales de estudiantes).
  const institutionalOnly = isVicerrectoria && !coordinatorOnly && !isInstructor && !isSuperAdmin && !isCoordinatorViewer;
  const singleHome = coordinatorOnly
    ? "/coordinator"
    : institutionalOnly ? "/institucional" : (isStudent ? "/portal" : "/dashboard");
  // Selector de inicio: doble rol, superadmin o profesor con rol institucional.
  const showRoleHome = (isDualRole || isSuperAdmin || (canSeeInstitutional && isInstructor))
    && !coordinatorOnly && !institutionalOnly;

  if (!authChecked) return <PageLoader />;
  if (!authUser) return <LoginScreen />;

  return (
    <Suspense fallback={<PageLoader />}>
      <a href="#main-content" className="skip-link">
        Saltar al contenido principal
      </a>
      <Routes>
        {/* Teacher/Admin dashboard */}
        <Route
          path="/dashboard/*"
          element={
            <ProtectedRoute allowedRoles={["instructor", "admin"]}>
              <ErrorBoundary sectionName="Dashboard Docente">
                <TeacherDashboard />
              </ErrorBoundary>
            </ProtectedRoute>
          }
        />

        {/* Coordinator dashboard (any non-student can access) */}
        <Route
          path="/coordinator"
          element={
            <ProtectedRoute allowedRoles={["instructor", "admin", "coordinator"]}>
              <ErrorBoundary sectionName="Panel Coordinador">
                <CoordinatorDashboard />
              </ErrorBoundary>
            </ProtectedRoute>
          }
        />

        {/* Resultados de aprendizaje (Super Admin) — página dedicada */}
        <Route
          path="/outcomes"
          element={
            <ProtectedRoute allowedRoles={["instructor", "admin"]}>
              <ErrorBoundary sectionName="Resultados de Aprendizaje">
                <LearningOutcomesAdmin />
              </ErrorBoundary>
            </ProtectedRoute>
          }
        />

        {/* Panel de administración (Super Admin) — uso de la plataforma */}
        <Route
          path="/admin"
          element={
            <ProtectedRoute allowedRoles={["instructor", "admin"]}>
              <ErrorBoundary sectionName="Panel de Administración">
                <AdminPanel />
              </ErrorBoundary>
            </ProtectedRoute>
          }
        />

        {/* Tablero institucional (superadmin, vicerrectoría, director de programa) */}
        <Route
          path="/institucional"
          element={
            <ProtectedRoute allowedRoles={["institutional"]}>
              <ErrorBoundary sectionName="Tablero institucional">
                <InstitutionalDashboard />
              </ErrorBoundary>
            </ProtectedRoute>
          }
        />

        {/* Student portal */}
        <Route
          path="/portal/*"
          element={
            <ProtectedRoute allowedRoles={["student"]}>
              <ErrorBoundary sectionName="Portal Estudiante">
                <StudentPortal />
              </ErrorBoundary>
            </ProtectedRoute>
          }
        />

        {/* Login page */}
        <Route path="/login" element={<LoginScreen />} />

        {/* Home — role selector for dual-role/superadmin, auto-redirect for single-role */}
        <Route
          path="/"
          element={
            showRoleHome
              ? <RoleHome />
              : <Navigate to={singleHome} replace />
          }
        />

        {/* Catch-all */}
        <Route
          path="*"
          element={
            showRoleHome
              ? <Navigate to="/" replace />
              : <Navigate to={singleHome} replace />
          }
        />
      </Routes>
    </Suspense>
  );
}

export default function App() {
  useEffect(() => {
    injectStyles();
  }, []);

  return (
    <BrowserRouter>
      <I18nProvider>
        <ThemeProvider>
          <ToastProvider>
            <AuthProvider>
              <ErrorBoundary sectionName="Visor de desempeño estudiantil">
                <AppRoutes />
              </ErrorBoundary>
            </AuthProvider>
          </ToastProvider>
        </ThemeProvider>
      </I18nProvider>
    </BrowserRouter>
  );
}
