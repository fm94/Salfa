/* Connect screen: point the GUI at a local or remote Salfa backend with its token. */

import { useState } from 'react';
import { KeyRound, Link2, Server } from 'lucide-react';
import { useStore } from '../lib/store';
import { SalfaMark } from './SalfaMark';
import { Button, InlineError, Input } from './ui';

export function ConnectScreen() {
  const connError = useStore((s) => s.connError);
  const savedBase = useStore((s) => s.baseUrl);
  const connectTo = useStore((s) => s.connectTo);
  const [baseUrl, setBaseUrl] = useState(savedBase || '');
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token.trim()) {
      setError('Paste the backend token — it is printed by `salfa serve` and stored in ~/.salfa/token on the backend host.');
      return;
    }
    setError('');
    setBusy(true);
    const ok = await connectTo(baseUrl.trim(), token.trim());
    setBusy(false);
    if (!ok) setError(useStore.getState().connError || 'Could not connect to that backend.');
  };

  return (
    <div className="screen">
      <form className="screen__card" onSubmit={submit} data-testid="connect-screen">
        <div className="screen__brand">
          <SalfaMark size={40} />
          <div>
            <div className="screen__title">Connect to Salfa</div>
            <div className="screen__sub">Your agent backend — local or on another machine.</div>
          </div>
        </div>

        {connError && !error && <InlineError>{connError}</InlineError>}
        {error && <InlineError>{error}</InlineError>}

        <label className="field">
          <span className="field__label"><Server size={12} style={{ verticalAlign: -1 }} /> Backend URL</span>
          <Input className="mono" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://127.0.0.1:8788 — leave empty for this page’s origin" data-testid="connect-url" />
          <span className="field__hint">Leave empty when the GUI is served by the backend itself. For a remote backend use the URL printed by `salfa serve`.</span>
        </label>

        <label className="field">
          <span className="field__label"><KeyRound size={12} style={{ verticalAlign: -1 }} /> Access token</span>
          <Input className="mono" type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="paste token…" data-testid="connect-token" autoFocus />
          <span className="field__hint">Find it in the terminal running <code>salfa serve</code>, or run <code>cat ~/.salfa/token</code> on the backend host (Windows: <code>%USERPROFILE%\\.salfa\\token</code>).</span>
        </label>

        <Button type="submit" variant="primary" size="lg" icon={Link2} loading={busy} data-testid="connect-submit">Connect</Button>

        <div className="screen__hint">
          Start the backend with <code>salfa serve</code>. The GUI is then at <code>http://127.0.0.1:8788</code>. Remote access: <code>salfa serve --host 0.0.0.0</code> and connect from any browser with the URL + token.
        </div>
      </form>
    </div>
  );
}

export default ConnectScreen;
