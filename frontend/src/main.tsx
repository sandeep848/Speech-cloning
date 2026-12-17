import { createRoot } from 'react-dom/client';
import App from './App';
import { Listening } from './features/research/Listening';
import { ErrorBoundary } from './components/ErrorBoundary';
import './style.css';

createRoot(document.getElementById('root')!).render(<ErrorBoundary>{window.location.hash === '#listen' ? <Listening /> : <App />}</ErrorBoundary>);
