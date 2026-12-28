import "@fontsource-variable/zalando-sans/wght.css";
import "@fontsource-variable/zalando-sans/wght-italic.css";
import { Component, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./style.css";

class Net extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false };
  static getDerivedStateFromError() { return { broken: true }; }
  render() {
    if (!this.state.broken) return this.props.children;
    return (
      <main className="boot">
        <p>Something on this screen broke. Your chats are safe.</p>
        <button type="button" className="main" onClick={() => location.reload()}>Reload Mantrana</button>
      </main>
    );
  }
}

createRoot(document.getElementById("root")!).render(<Net><App /></Net>);
