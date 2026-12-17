import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/tokens.css";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/components.css";
import "./styles/pages.css";
import "./styles/zoom.css";
import "./styles/inspections.css";
import "./styles/chat.css";
import "./styles/candidates.css";
import "./styles/tools.css";
import "./styles/models.css";
import "./styles/models-eval.css";
import "./styles/datasets.css";
import { App } from "./App";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
