import { createBrowserRouter, Navigate } from "react-router-dom";
import { AuthGate } from "./auth/AuthGate";
import { LoginPage } from "./auth/LoginPage";
import { AppLayout } from "./layout/AppLayout";
import { LiveProvider } from "./live/LiveProvider";
import { ProjectsPage } from "./pages/ProjectsPage";
import { HomePage } from "./pages/HomePage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { SearchPage } from "./pages/SearchPage";
import { AdminPage } from "./pages/AdminPage";
import { AccountPage } from "./pages/AccountPage";
import { ProjectLayout } from "./pages/project/ProjectLayout";
import { DashboardPage } from "./pages/project/DashboardPage";
import { ItemsPage } from "./pages/project/ItemsPage";
import { ItemPage } from "./pages/project/ItemPage";
import { DocumentsPage } from "./pages/project/DocumentsPage";
import { DocumentView } from "./pages/project/DocumentView";
import { CompareView } from "./pages/project/document/CompareView";
import { ComparePage } from "./pages/project/ComparePage";
import { StructurePage } from "./pages/project/StructurePage";
import { ArchitecturePage } from "./pages/project/ArchitecturePage";
import { DiagramEditor } from "./pages/project/DiagramEditor";
import { TraceabilityPage } from "./pages/project/TraceabilityPage";
import { ChangesPage } from "./pages/project/ChangesPage";
import { VerificationPage } from "./pages/project/VerificationPage";
import { VariantsPage } from "./pages/project/VariantsPage";
import { BaselinesPage } from "./pages/project/BaselinesPage";
import { ActivityPage } from "./pages/project/ActivityPage";
import { ReportsPage } from "./pages/project/reports/ReportsPage";
import { ReportView } from "./pages/project/reports/ReportView";
import { SettingsPage } from "./pages/project/SettingsPage";
import { RisksPage } from "./pages/project/RisksPage";
import { RatingMatricesPage } from "./pages/project/RatingMatricesPage";
import { PlansPage } from "./pages/project/PlansPage";
import { BoardsPage } from "./pages/project/BoardsPage";
import { TimelinePage } from "./pages/project/TimelinePage";
import { TimesheetPage } from "./pages/project/TimesheetPage";
import { CodePage } from "./pages/project/CodePage";
import { ConnectorsPage } from "./pages/project/ConnectorsPage";
import { EvidencePage } from "./pages/project/EvidencePage";
import { ChainsPage } from "./pages/project/ChainsPage";
import { ChainPage } from "./pages/project/ChainPage";
import { ShelfPage } from "./pages/project/ShelfPage";
import { NotFound } from "./components/NotFound";
import { RouteError } from "./components/RouteError";

export const router = createBrowserRouter([
  { path: "/login", element: <LoginPage /> },
  {
    element: <AuthGate><LiveProvider><AppLayout /></LiveProvider></AuthGate>,
    errorElement: <RouteError />,
    children: [
      { path: "/", element: <HomePage /> },
      { path: "/projects", element: <ProjectsPage /> },
      { path: "/approvals", element: <ApprovalsPage /> },
      { path: "/search", element: <SearchPage /> },
      { path: "/admin", element: <AdminPage /> },
      { path: "/account", element: <AccountPage /> },
      {
        path: "/p/:projectKey",
        element: <ProjectLayout />,
        children: [{ errorElement: <RouteError />, children: [
          { index: true, element: <DashboardPage /> },
          { path: "items", element: <ItemsPage /> },
          { path: "items/:itemKey", element: <ItemPage /> },
          { path: "documents", element: <DocumentsPage /> },
          { path: "documents/:specKey", element: <DocumentView /> },
          { path: "documents/:specKey/compare", element: <CompareView /> },
          { path: "structure", element: <StructurePage /> },
          { path: "structure-compare", element: <ComparePage /> },
          { path: "architecture", element: <ArchitecturePage /> },
          { path: "architecture/:diagramKey", element: <DiagramEditor /> },
          { path: "traceability", element: <TraceabilityPage /> },
          { path: "changes", element: <ChangesPage /> },
          { path: "verification", element: <VerificationPage /> },
          { path: "variants", element: <VariantsPage /> },
          { path: "baselines", element: <BaselinesPage /> },
          { path: "reports", element: <ReportsPage /> },
          { path: "reports/:reportId", element: <ReportView /> },
          { path: "activity", element: <ActivityPage /> },
          { path: "settings", element: <SettingsPage /> },
          { path: "risks", element: <RisksPage /> },
          { path: "matrices", element: <RatingMatricesPage /> },
          { path: "plans", element: <PlansPage /> },
          { path: "boards", element: <BoardsPage /> },
          { path: "timeline", element: <TimelinePage /> },
          { path: "timesheet", element: <TimesheetPage /> },
          { path: "code", element: <CodePage /> },
          { path: "connectors", element: <ConnectorsPage /> },
          { path: "evidence", element: <EvidencePage /> },
          { path: "chains", element: <ChainsPage /> },
          { path: "chains/:chainKey", element: <ChainPage /> },
          { path: "shelf", element: <ShelfPage /> },
        ] }],
      },
      { path: "/home", element: <Navigate to="/" replace /> },
      { path: "*", element: <NotFound /> },
    ],
  },
]);
