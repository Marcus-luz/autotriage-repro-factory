import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AppShell } from "@/components/app/AppShell";
import { TenantProvider } from "@/components/tenant-provider";
import { ThemeProvider } from "@/components/theme-provider";
import { ControlPlanePlaceholderPage } from "@/pages/app/ControlPlanePlaceholderPage";
import { InvestigationRoomPage } from "@/pages/app/InvestigationRoomPage";
import { NewInvestigationPage } from "@/pages/app/NewInvestigationPage";
import { WorkspaceOverviewPage } from "@/pages/app/WorkspaceOverviewPage";
import { LandingPage } from "@/pages/LandingPage";

export function App() {
  return (
    <ThemeProvider defaultTheme="light">
      <TenantProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/" element={<LandingPage />} />
            <Route path="/app" element={<AppShell />}>
              <Route index element={<WorkspaceOverviewPage />} />
              <Route path="new" element={<NewInvestigationPage />} />
              <Route path="runs/:id" element={<InvestigationRoomPage />} />
              <Route path="evals" element={<ControlPlanePlaceholderPage section="evals" />} />
              <Route
                path="governance"
                element={<ControlPlanePlaceholderPage section="governance" />}
              />
            </Route>
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </BrowserRouter>
      </TenantProvider>
    </ThemeProvider>
  );
}

export default App;
