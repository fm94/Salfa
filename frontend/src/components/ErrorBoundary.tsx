/* Top-level render error boundary: a bug in one view shows a recoverable crash screen instead
   of a blank window. App state stays in zustand / the backend, so reloading is safe. */

import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props { children: ReactNode }
interface State { error: Error | null }

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Keep diagnostics in the console (no secrets; component stacks only) without hiding the error.
    console.error('Salfa UI error:', error, info.componentStack);
  }

  render(): ReactNode {
    if (!this.state.error) return this.props.children;
    const message = String(this.state.error.message || this.state.error);
    return (
      <div className="crash" data-testid="crash-screen">
        <div className="crash__card">
          <div className="crash__title">Something went wrong</div>
          <div className="crash__hint">
            Salfa hit an unexpected interface error. Your tasks and data are safe on the backend.
          </div>
          <div className="crash__actions">
            <button type="button" className="btn btn--primary btn--lg" onClick={() => window.location.reload()}>
              <span>Reload Salfa</span>
            </button>
          </div>
          <details className="crash__details">
            <summary>Technical details</summary>
            <pre>{message}</pre>
          </details>
        </div>
      </div>
    );
  }
}
