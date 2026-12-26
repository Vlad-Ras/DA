import React from 'react';

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export default class ErrorBoundary extends React.Component<{ children: React.ReactNode }, ErrorBoundaryState> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false, message: '' };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, message: error?.message || 'Непредвиденная ошибка отображения.' };
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="login-page">
          <div className="login-card" role="alert">
            <h1>Сбой интерфейса</h1>
            <p className="login-sub">
              Приложение остановило отображение, чтобы предотвратить потерю данных. Перезагрузите рабочее окно.
            </p>
            <div className="notice notice--error">
              <span>{this.state.message}</span>
            </div>
            <button type="button" className="btn primary" onClick={() => window.location.reload()}>
              Перезагрузить интерфейс
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
