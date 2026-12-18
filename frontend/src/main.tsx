import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { startPresence } from './presence';
import './styles.css';
import './theme.css';

void startPresence();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
