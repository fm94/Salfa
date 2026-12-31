import { createRoot } from 'react-dom/client';
import './styles/tokens.css';
import './styles/base.css';
import './styles/shell.css';
import './styles/chat.css';
import './styles/tabs.css';
import './styles/pages.css';
import './styles/dialogs.css';
import './styles/features.css';
import App from './App';
import { ErrorBoundary } from './components/ErrorBoundary';

const root = document.getElementById('root');
if (root) createRoot(root).render(<ErrorBoundary><App /></ErrorBoundary>);
