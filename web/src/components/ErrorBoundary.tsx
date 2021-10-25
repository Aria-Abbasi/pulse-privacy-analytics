"use client";

import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("dashboard_error_boundary", error.message, info.componentStack);
  }

  reset = (): void => {
    this.setState({ error: null });
  };

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div className="state state-error" role="alert">
          <p className="state-title">This panel crashed</p>
          <p className="state-body">{this.state.error.message}</p>
          <button type="button" className="button" onClick={this.reset}>
            Reload panel
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
