import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { readConfig } from "./lib/config";
import { App } from "./pages/console/App";
import "./styles.css";
import "./pages/console/console.css";

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <App cfg={readConfig()} />
    </StrictMode>,
  );
}
