import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { GroupPage } from "./GroupPage";
import "./style.css";

const code = location.pathname.match(/^\/g\/([\w-]+)$/)?.[1];
createRoot(document.getElementById("root")!).render(<StrictMode>{code ? <GroupPage code={code} /> : <App />}</StrictMode>);
