/* Settings → Update: current version, last check, one button to check and one to install.
   Desktop installs download the single platform installer in the Electron shell, close and
   reopen with the new version; source checkouts still pull + rebuild through the backend. */

import { useCallback, useEffect, useState } from 'react';
import { Download, Loader2, RefreshCw } from 'lucide-react';
import { api } from '../../lib/api';
import { cls, dateTime, relativeTime } from '../../lib/format';
import { desktopApi } from '../../lib/desktop';
import { useStore } from '../../lib/store';
import { Button, InlineError, SectionCard } from '../../components/ui';
import type { UpdateStatus } from '../../lib/types';

const UPDATE_REASON: Record<string, string> = {
  up_to_date: 'You are running the latest version.',
  update_available: 'A new version is available.',
  dirty: 'Local changes — commit or stash them before updating.',
  diverged: 'Branch diverged — fast-forward is not possible.',
  ahead: 'Local commits not pushed yet.',
  fetch_failed: 'Could not reach the update server.',
  no_remote: 'No such git remote.',
  no_repo: 'Not a git checkout.',
  no_branch: 'Remote branch not found.',
  not_checked: 'Click “Check for updates” to look for a new version.',
  unsupported_platform: 'No installer for this platform in the latest release.',
  missing_checksum: 'Release has no checksum — update refused.',
  invalid_setting: 'Invalid update settings in config.yaml.',
};

type Phase = 'idle' | 'downloading' | 'verifying' | 'installing' | 'applying' | 'restarting' | 'done' | 'error';

export function UpdateSection() {
  const metaVersion = useStore((s) => s.meta?.version);
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState('');
  const [applying, setApplying] = useState(false);
  const [phase, setPhase] = useState<Phase>('idle');
  const [phaseMsg, setPhaseMsg] = useState('');
  const [percent, setPercent] = useState(0);
  const [applyError, setApplyError] = useState('');

  const applyStatus = useCallback((st: UpdateStatus | null) => {
    setStatus(st);
    useStore.setState({ updateStatus: st });
  }, []);

  useEffect(() => {
    const desktop = desktopApi();
    if (!desktop?.onUpdateProgress) return undefined;
    return desktop.onUpdateProgress((p) => {
      if (!p) return;
      if (p.phase === 'downloading') {
        const value = typeof p.percent === 'number' ? p.percent : 0;
        setPhase('downloading');
        setPercent(Math.max(0, Math.min(100, value)));
        setPhaseMsg(`Downloading update… ${Math.round(Math.max(0, Math.min(100, value)))}%`);
      } else if (p.phase === 'verifying') {
        setPhase('verifying');
        setPercent(100);
        setPhaseMsg('Verifying update…');
      } else if (p.phase === 'installing') {
        setPhase('installing');
        setPercent(100);
        setPhaseMsg('Installing update — Salfa closes and reopens automatically…');
      }
    });
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const cached = await api.updateStatus(false);
        if (!cancelled) {
          setStatus(cached);
          setCheckError('');
        }
      } catch { /* fall through to the fresh check */ }
      try {
        const fresh = await api.updateStatus(true);
        if (cancelled) return;
        applyStatus(fresh);
        setCheckError('');
      } catch (err) {
        if (!cancelled) setCheckError((err as Error).message);
      }
    })();
    return () => { cancelled = true; };
  }, [applyStatus]);

  const check = async () => {
    setChecking(true);
    setCheckError('');
    setPhase('idle');
    setApplyError('');
    try {
      const st = await api.updateStatus(true);
      applyStatus(st);
    } catch (err) {
      setCheckError((err as Error).message);
    } finally {
      setChecking(false);
    }
  };

  const waitForRestart = async (): Promise<void> => {
    const started = Date.now();
    while (Date.now() - started < 60_000) {
      await new Promise((r) => window.setTimeout(r, 1000));
      try {
        const h = await api.health();
        if (h.ok) {
          setPhase('done');
          setPhaseMsg('Done — reloading…');
          window.setTimeout(() => window.location.reload(), 400);
          return;
        }
      } catch { /* still restarting */ }
    }
    setPhase('error');
    setApplyError('Restart timed out.');
    setApplying(false);
  };

  const apply = async () => {
    setApplying(true);
    setApplyError('');
    setPercent(0);
    setPhase('downloading');
    setPhaseMsg('Downloading update…');
    try {
      const fresh = await api.updateStatus(true);
      applyStatus(fresh);
      if (!fresh.can_update) throw new Error(UPDATE_REASON[fresh.reason] || 'There is no update to install.');
      const desktop = desktopApi();
      if (fresh.mode === 'desktop') {
        if (typeof desktop?.installUpdate !== 'function') {
          throw new Error('Install this release once from the GitHub Releases page; in-app updates need the new desktop shell.');
        }
        const res = await desktop.installUpdate({
          version: fresh.latest_version || '',
          asset: fresh.asset || '',
          asset_url: fresh.asset_url || '',
          sha256_url: fresh.sha256_url || '',
          asset_digest: fresh.asset_digest || '',
          asset_size: fresh.asset_size || 0,
        });
        if (!res?.ok) throw new Error(res?.error || 'Update failed.');
        setPhase('installing');
        setPercent(100);
        setPhaseMsg('Installing update — Salfa closes and reopens automatically…');
        return; // the shell quits and relaunches; keep the progress visible until then
      }
      setPhase('applying');
      setPhaseMsg('Updating Salfa…');
      const res = await api.updateApply(true);
      applyStatus(res.status);
      if (!res.ok) throw new Error(res.error || 'Update failed.');
      if (res.restarting) {
        setPhase('restarting');
        setPhaseMsg('Restarting Salfa…');
        setApplying(false);
        void waitForRestart();
        return;
      }
      setPhase('done');
      setPhaseMsg(`Updated to ${res.after || res.status?.version || 'the latest version'}.`);
      setApplying(false);
    } catch (err) {
      setPhase('error');
      setApplyError((err as Error).message || 'Update failed.');
      setApplying(false);
    }
  };

  const reason = status?.reason || '';
  const busy = applying || ['downloading', 'verifying', 'installing', 'applying', 'restarting'].includes(phase);
  const disabledBySetting = status?.enabled === false;
  const mode = status?.mode || '';
  const missingDesktopUpdater = mode === 'desktop' && typeof desktopApi()?.installUpdate !== 'function';
  const canUpdate = !!status?.can_update && !disabledBySetting && !busy && !missingDesktopUpdater;
  const version = status?.version || metaVersion || '';

  const statusLine = (() => {
    if (!status) return '';
    if (reason === 'update_available') {
      const target = status.latest_tag || (status.latest_version ? `v${status.latest_version}` : 'a new version');
      if (mode === 'git') return `${status.behind} new commit${status.behind === 1 ? '' : 's'} available on ${status.branch || 'the tracked branch'}.`;
      return `Version ${target} is available.`;
    }
    if (reason === 'up_to_date') return `${UPDATE_REASON.up_to_date}${status.latest_tag ? ` (${status.latest_tag})` : ''}`;
    return UPDATE_REASON[reason] || reason || '';
  })();

  const progressVisible = phase !== 'idle';
  const determinate = ['downloading', 'verifying', 'installing'].includes(phase);

  return (
    <SectionCard
      title="Update Salfa"
      description="Check for a new version and install it. Salfa closes and reopens automatically when it is done."
      actions={(
        <Button size="sm" variant="secondary" icon={RefreshCw} loading={checking} disabled={busy} onClick={() => void check()} data-testid="update-check">
          Check for updates
        </Button>
      )}
    >
      {checkError && <InlineError>{checkError}</InlineError>}
      {!status && !checkError && (
        <div className="muted" style={{ fontSize: 12.5 }}>
          <Loader2 size={13} className="spin" /> Reading current version…
        </div>
      )}
      {status && (
        <div className="update-simple" data-testid="update-status" data-reason={reason} data-mode={mode}>
          <div className="update-simple__head">
            <div>
              <div className="update-simple__label">Current version</div>
              <div className="update-simple__version" data-testid="update-current-version">v{version || '—'}</div>
            </div>
            {status.latest_tag && status.behind > 0 && (
              <div className="update-simple__next">
                <div className="update-simple__label">Latest version</div>
                <div className="update-simple__version update-simple__version--new" data-testid="update-latest-version">{status.latest_tag}</div>
              </div>
            )}
          </div>
          <div className="muted update-simple__meta" data-testid="update-last-checked">
            {status.checked_at
              ? `Last checked ${dateTime(status.checked_at)} (${relativeTime(status.checked_at)})`
              : 'Not checked yet'}
          </div>
          {statusLine && <div className="update-simple__note" data-testid="update-note">{statusLine}</div>}
          {status.error && reason !== 'up_to_date' && reason !== 'update_available' && (
            <div style={{ marginTop: 8 }}><InlineError>{status.error}</InlineError></div>
          )}
          {disabledBySetting && (
            <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
              Self-update is disabled in config.yaml (update.enabled).
            </div>
          )}
          {missingDesktopUpdater && (
            <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
              Open the Salfa desktop app on that machine to install this update.
            </div>
          )}
          {status.can_update && (
            <div className="row" style={{ marginTop: 14, gap: 8 }}>
              <Button
                variant="primary" icon={Download} disabled={!canUpdate} loading={busy}
                onClick={() => void apply()} data-testid="update-apply"
              >
                {busy ? 'Updating…' : 'Update'}
              </Button>
            </div>
          )}
        </div>
      )}

      {progressVisible && (
        <div className={cls('update-progress', `is-${phase}`)} data-testid="update-progress" data-phase={phase}>
          <div
            className="update-progress__bar" role="progressbar"
            aria-valuemin={0} aria-valuemax={100} aria-valuenow={determinate ? percent : undefined}
            aria-valuetext={phase === 'error' ? (applyError || 'Update failed') : phaseMsg}
          >
            <span style={determinate ? { width: `${percent}%` } : undefined} />
          </div>
          <div className="update-progress__row">
            <span data-testid="update-state">
              {phase === 'error' ? (applyError || 'Update failed.') : phaseMsg}
            </span>
            {phase === 'error' && !busy && (
              <Button type="button" size="sm" variant="ghost" onClick={() => { setPhase('idle'); setApplyError(''); }}>
                Dismiss
              </Button>
            )}
          </div>
        </div>
      )}
    </SectionCard>
  );
}
