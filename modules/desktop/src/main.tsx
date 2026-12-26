import React from 'react';
import ReactDOM from 'react-dom/client';
import '@fontsource/nunito/400.css';
import '@fontsource/nunito/500.css';
import '@fontsource/nunito/600.css';
import '@fontsource/nunito/700.css';
import '@fontsource/exo-2/700.css';
import '@fontsource/exo-2/800.css';
import './styles.css';
import { applyDesignTokens } from './theme';
import ErrorBoundary from './components/ErrorBoundary';
import App from './App';

applyDesignTokens();
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>
);
