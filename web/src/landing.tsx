import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { MotionConfig } from "motion/react";
import { readConfig } from "./lib/config";
import { LandingPage } from "./pages/landing/landing-page";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <MotionConfig reducedMotion="user">
      <LandingPage config={readConfig()} />
    </MotionConfig>
  </StrictMode>,
);
