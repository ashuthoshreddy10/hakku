import React from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/noto-sans/400.css";
import "@fontsource/noto-sans/600.css";
import "@fontsource/noto-sans-telugu/400.css";
import "@fontsource/noto-sans-telugu/600.css";
import "@fontsource/noto-sans-devanagari/400.css";
import "@fontsource/noto-sans-devanagari/600.css";
import "./styles.css";
import App from "./App.jsx";
import { applyMotion } from "./lib/winter.js";

applyMotion();

createRoot(document.getElementById("root")).render(<React.StrictMode><App /></React.StrictMode>);
