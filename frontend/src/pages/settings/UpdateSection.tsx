/* Settings → Update: git checkouts pull + rebuild; binary / wheel installs update from GitHub Releases. */

import { useCallback, useEffect, useState } from 'react';
import {
  ChevronDown, Download, GitCommitHorizontal, Loader2, RefreshCw, Save, Tag,
} from 'lucide-react';
import { api } from '../../lib/api';
import { cls, dateTime, relativeTime } from '../../lib/format';
import { applySettingsPatch } from '../../lib/settings';
import { useStore } from '../../lib/store';
import { Badge, Button, Field, InlineError, Input, SectionCard, Switch } from '../../components/ui';
import type { UpdateStatus } from '../../lib/types';

const UPDATE_REASON: Record<string, string> = {
  up_to_date: 'Up to date',
  update_available: 'Update available',
  dirty: 'Local changes — commit or stash them first',
  diverged: 'Branch diverged — fast-forward is not possible',
  ahead: 'Local commits not pushed yet',
  fetch_failed: 'Could not reach the remote',
  no_remote: 'No such git remote',
  no_repo: 'Not a git checkout',
  no_branch: 'Remote branch not found',
  not_checked: 'Not checked yet',
  unsupported_platform: 'No build for this platform',
  missing_checksum: 'Release has no checksum — update refused',
};

function reasonTone(reason: string): 'green' | 'accent' | 'red' | 'amber' {
  if (reason === 'up_to_date') return 'green';
  if (reason === 'update_available') return 'accent';
  if (['fetch_failed', 'no_remote', 'no_repo', 'no_branch', 'unsupported_platform'].includes(reason)) return 'red';
  return 'amber';
}

export function UpdateSection() {
  const settings = useStore((s) => s.settings)!;
  const toast = useStore((s) => s.toast);
  const up = settings.update;
  // editable settings draft
  const [enabled, setEnabled] = useState(up.enabled);
  const [repository, setRepository] = useState(up.repository || 'fm94/Salfa');
  const [remote, setRemote] = useState(up.remote);
  const [branch, setBranch] = useState(up.branch);
  const [autoRestart, setAutoRestart] = useState(up.restart);
  const [autoCheck, setAutoCheck] = useState(up.auto_check !== false);
  const [installCmd, setInstallCmd] = useState(up.install_command);
  const [buildCmd, setBuildCmd] = useState(up.build_command);
  const [saving, setSaving] = useState(false);
  // update state
  const [status, setStatus] = useState<UpdateStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState('');
  const [applying, setApplying] = useState(false);
  const [phase, setPhase] = useState<'idle' | 'applying' | 'restarting' | 'done' | 'error'>('idle');
  const [phaseMsg, setPhaseMsg] = useState('');
  const [applyError, setApplyError] = useState('');

  const loadLocal = useCallback(async () => {
    try {
      const st = await api.updateStatus(false);
      setStatus(st);
      useStore.setState({ updateStatus: st });
      setCheckError('');
      return st;
    } catch (err) {
      setCheckError((err as Error).message);
      return null;
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      // Show the persisted background-check result immediately, then always ask GitHub/git
      // for a fresh answer when the panel opens — a cached "up to date" from an earlier
      // version or release must never hide a new release.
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
        setStatus(fresh);
        useStore.setState({ updateStatus: fresh });
        setCheckError('');
      } catch (err) {
        if (!cancelled) setCheckError((err as Error).message);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  const mode = status?.mode || 'git';
  const isRelease = mode === 'binary' || mode === 'package';

  const check = async () => {
    setChecking(true);
    setCheckError('');
    setPhase('idle');
    setApplyError('');
    try {
      const st = await api.updateStatus(true);
      setStatus(st);
      useStore.setState({ updateStatus: st });
      if (st.mode === 'binary' || st.mode === 'package') {
        if (st.reason === 'up_to_date') toast('success', 'Salfa is up to date', `v${st.version} is the latest release (${st.latest_tag || 'latest'})`);
        else if (st.reason === 'update_available') toast('info', `Update available: ${st.latest_tag}`, `Current v${st.version} → ${st.latest_tag}`);
        else if (st.reason === 'fetch_failed') toast('error', 'Could not check GitHub Releases', st.error);
      } else if (st.reason === 'up_to_date') {
        toast('success', 'Salfa is up to date', `${st.branch} @ ${st.sha}`);
      } else if (st.reason === 'update_available') {
        toast('info', `${st.behind} new commit${st.behind === 1 ? '' : 's'} available`);
      }
    } catch (err) {
      setCheckError((err as Error).message);
    } finally {
      setChecking(false);
    }
  };

  const waitForRestart = async (): Promise<boolean> => {
    const started = Date.now();
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => window.setTimeout(r, 1000));
      try {
        const h = await api.health();
        if (h.ok) {
          setPhase('done');
          setPhaseMsg('Done — reloading…');
          window.setTimeout(() => window.location.reload(), 500);
          return true;
        }
      } catch { /* still restarting */ }
      if (Date.now() - started > 60_000) break;
    }
    setPhase('error');
    setApplyError('Restart timed out.');
    return false;
  };

  const apply = async () => {
    setApplying(true);
    setPhase('applying');
    setPhaseMsg('Updating…');
    setApplyError('');
    try {
      const res = await api.updateApply(true);
      setStatus(res.status);
      useStore.setState({ updateStatus: res.status });
      if (!res.ok) {
        setPhase('error');
        setApplyError(res.error || 'Update failed.');
        return;
      }
      if (res.restarting) {
        setPhase('restarting');
        setPhaseMsg('Restarting…');
        setApplying(false);
        void waitForRestart();
        return;
      }
      setPhase('done');
      setPhaseMsg(`Updated to ${res.after || res.status?.version || 'the latest version'}`);
    } catch (err) {
      setPhase('error');
      setApplyError((err as Error).message || 'Update failed.');
    } finally {
      setApplying(false);
    }
  };

  const save = async () => {
    setSaving(true);
    try {
      await applySettingsPatch({
        update: {
          enabled, repository: repository.trim() || 'fm94/Salfa', remote: remote.trim() || 'origin',
          branch: branch.trim(), restart: autoRestart, auto_check: autoCheck,
          install_command: installCmd.trim(), build_command: buildCmd.trim(),
        },
      });
      toast('success', 'Update settings saved');
      await loadLocal();
    } catch { /* toast handled */ } finally {
      setSaving(false);
    }
  };

  const reason = status?.reason || '';
  const busy = applying || phase === 'restarting';
  const canUpdate = !!status?.can_update && enabled && !busy;
  const ahead = status?.ahead || 0;

  return (
    <>
      <SectionCard
        title="Update Salfa"
        description={isRelease
          ? 'Updates from GitHub Releases; tasks, settings and memory stay.'
          : 'Pull, rebuild and restart this checkout.'}
        actions={<Button size="sm" variant="secondary" icon={RefreshCw} loading={checking} onClick={check} data-testid="update-check">Check for updates</Button>}
      >
        {checkError && <InlineError>{checkError}</InlineError>}
        {!status && !checkError && <div className="muted" style={{ fontSize: 12.5 }}><Loader2 size={13} className="spin" /> Reading update channel…</div>}
        {status && (
          <>
            {isRelease ? (
              <>
                <div className="update-status" data-testid="update-status" data-reason={reason} data-mode={mode}>
                  <div className="update-status__main">
                    <Badge tone={reasonTone(reason)}>
                      {UPDATE_REASON[reason] || reason || 'unknown'}
                    </Badge>
                    <span className="badge badge--mono"><GitCommitHorizontal size={11} />v{status.version || '—'}</span>
                    {status.latest_tag && (
                      <Badge tone={status.behind > 0 ? 'accent' : 'neutral'}><Tag size={11} />{status.latest_tag}</Badge>
                    )}
                    {status.asset && <Badge><Download size={11} />{status.asset}</Badge>}
                    {status.behind > 0 && <Badge tone="accent">{status.behind} release behind</Badge>}
                  </div>
                  <div className="update-status__repo mono" title={status.repo}>
                    <a href={status.repo_url || status.repo} target="_blank" rel="noreferrer noopener">{status.repository || 'fm94/Salfa'}</a>
                    {status.release_url ? <>  →  <a href={status.release_url} target="_blank" rel="noreferrer noopener">{status.latest_tag || 'releases'}</a></> : null}
                    {'  ·  GitHub Releases (latest)'}
                  </div>
                  {mode === 'binary' && status.executable && (
                    <div className="update-status__repo mono" title={status.executable}>binary: {status.executable}</div>
                  )}
                  {status.error && reason !== 'up_to_date' && reason !== 'update_available' && (
                    <div style={{ marginTop: 8 }}><InlineError>{status.error}</InlineError></div>
                  )}
                  <div className="muted" style={{ fontSize: 11.5, marginTop: 6 }}>
                    {status.last_update_at ? `Last update: ${dateTime(status.last_update_at)} · ` : ''}
                    {status.checked_at ? `Checked ${relativeTime(status.checked_at)}` : 'Not checked against GitHub Releases yet — press “Check for updates”.'}
                    {status.published_at ? ` · released ${status.published_at.slice(0, 10)}` : ''}
                  </div>
                </div>

                <div className="row" style={{ marginTop: 12, gap: 8, flexWrap: 'wrap' }}>
                  <Button
                    variant="primary" icon={RefreshCw} disabled={!canUpdate} loading={busy}
                    onClick={() => void apply()} data-testid="update-apply"
                    title={!enabled ? 'Self-update is disabled below' : !status.can_update ? UPDATE_REASON[reason] || 'No update to apply' : ''}
                  >
                    {busy ? (phase === 'restarting' ? 'Restarting…' : 'Updating…') : status.auto_restart === false ? 'Update now' : 'Update & restart'}
                  </Button>
                  {reason === 'up_to_date' && <span className="muted" style={{ fontSize: 12 }}>Already on the latest release.</span>}
                </div>
              </>
            ) : !status.available ? (
              <div className="inline-warn">
                {status.error || 'Salfa is not running from a git checkout — self-update is unavailable. Set the checkout path below if it lives elsewhere.'}
              </div>
            ) : (
              <>
                <div className="update-status" data-testid="update-status" data-reason={reason} data-mode={mode}>
                  <div className="update-status__main">
                    <Badge tone={reasonTone(reason)}>
                      {UPDATE_REASON[reason] || reason || 'unknown'}
                    </Badge>
                    <span className="badge badge--mono"><GitCommitHorizontal size={11} />{status.sha || '—'}</span>
                    <Badge><Tag size={11} />{status.branch || status.current_branch || '—'}</Badge>
                    {status.behind > 0 && <Badge tone="accent">{status.behind} behind</Badge>}
                    {ahead > 0 && <Badge tone="amber">{ahead} ahead</Badge>}
                    {status.dirty && <Badge tone="amber">{status.dirty_count} changed file{status.dirty_count === 1 ? '' : 's'}</Badge>}
                  </div>
                  <div className="update-status__repo mono" title={status.repo}>{status.repo || '—'}{status.upstream ? `  →  ${status.upstream}` : ''}</div>
                  {status.error && reason !== 'up_to_date' && reason !== 'update_available' && <div style={{ marginTop: 8 }}><InlineError>{status.error}</InlineError></div>}
                  {status.dirty_files.length > 0 && (
                    <div className="update-status__dirty mono">
                      {status.dirty_files.slice(0, 6).map((f) => <span key={f}>{f}</span>)}
                      {status.dirty_count > 6 && <span>+{status.dirty_count - 6} more</span>}
                    </div>
                  )}
                  <div className="muted" style={{ fontSize: 11.5, marginTop: 6 }}>
                    {status.last_update_at ? `Last update: ${dateTime(status.last_update_at)} · ` : ''}
                    {status.checked_at ? `Checked ${relativeTime(status.checked_at)}` : 'Not checked against the remote yet — press “Check for updates”.'}
                  </div>
                </div>

                {status.commits.length > 0 && (
                  <div className="update-commits" data-testid="update-commits">
                    <div className="update-commits__label">New commits on {status.upstream}</div>
                    {status.commits.slice(0, 12).map((c) => (
                      <div key={c.sha} className="update-commit">
                        <span className="mono update-commit__sha">{c.short}</span>
                        <span className="truncate grow">{c.subject}</span>
                        <span className="muted update-commit__meta">{c.author} · {relativeTime(Date.parse(c.date) / 1000)}</span>
                      </div>
                    ))}
                    {status.commits.length > 12 && <div className="muted" style={{ fontSize: 11.5 }}>+{status.commits.length - 12} more</div>}
                  </div>
                )}

                <div className="row" style={{ marginTop: 12, gap: 8, flexWrap: 'wrap' }}>
                  <Button
                    variant="primary" icon={RefreshCw} disabled={!canUpdate} loading={busy}
                    onClick={() => void apply()} data-testid="update-apply"
                    title={!enabled ? 'Self-update is disabled below' : !status.can_update ? UPDATE_REASON[reason] || 'No update to apply' : ''}
                  >
                    {busy ? (phase === 'restarting' ? 'Restarting…' : 'Updating…') : status.auto_restart === false ? 'Update now' : 'Update & restart'}
                  </Button>
                  {reason === 'up_to_date' && <span className="muted" style={{ fontSize: 12 }}>Already on the newest commit.</span>}
                </div>
              </>
            )}
          </>
        )}

        {phase !== 'idle' && (
          <div className={cls('update-progress', `is-${phase}`)} data-testid="update-progress" data-phase={phase}>
            <div className="update-progress__bar" role="progressbar" aria-valuetext={phase === 'error' ? (applyError || 'Update failed') : phaseMsg}>
              <span />
            </div>
            <div className="update-progress__row">
              <span data-testid="update-state">
                {phase === 'error' ? (applyError || 'Update failed.') : phaseMsg}
              </span>
              {phase === 'error' && (
                <Button type="button" size="sm" variant="ghost" onClick={() => { setPhase('idle'); setApplyError(''); }}>Dismiss</Button>
              )}
            </div>
          </div>
        )}
      </SectionCard>

      <SectionCard title="Update settings">
        {isRelease ? (
          <div className="grid-2">
            <Field label="GitHub repository" hint="Owner/repo whose releases are checked and downloaded.">
              <Input className="mono" value={repository} onChange={(e) => setRepository(e.target.value)} placeholder="fm94/Salfa" data-testid="update-repository" />
            </Field>
            <Field label="Update channel" hint="Prebuilt binaries and wheels follow the latest stable GitHub Release.">
              <Input className="mono" value="GitHub Releases · latest" disabled data-testid="update-channel" />
            </Field>
          </div>
        ) : (
          <div className="grid-2">
            <Field label="Git remote"><Input className="mono" value={remote} onChange={(e) => setRemote(e.target.value)} data-testid="update-remote" /></Field>
            <Field label="Branch" hint="Empty = the currently checked-out branch."><Input className="mono" value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="(current branch)" data-testid="update-branch" /></Field>
          </div>
        )}
        <div className="grid-2" style={{ marginTop: 10 }}>
          <div className="row" style={{ gap: 10 }}>
            <Switch checked={enabled} onChange={setEnabled} label="Self-update enabled" />
            <span style={{ fontSize: 12.5 }}>Self-update enabled</span>
          </div>
          <div className="row" style={{ gap: 10 }}>
            <Switch checked={autoRestart} onChange={setAutoRestart} label="Restart after update" />
            <span style={{ fontSize: 12.5 }}>Restart after a successful update</span>
          </div>
        </div>
        <div className="row" style={{ gap: 10, marginTop: 10 }}>
          <Switch checked={autoCheck} onChange={setAutoCheck} label="Check for updates automatically" />
          <span style={{ fontSize: 12.5 }}>Check in the background about once a day and show an update badge</span>
        </div>
        {!isRelease && (
          <details className="advanced" style={{ marginTop: 12 }}>
            <summary><ChevronDown size={14} /> Advanced: custom commands</summary>
            <div className="grid-2" style={{ marginTop: 10 }}>
              <Field label="Install command" hint="Runs in the checkout root after git pull. Empty = auto (pip/uv editable install of backend/)."><Input className="mono" value={installCmd} onChange={(e) => setInstallCmd(e.target.value)} placeholder="(auto: pip install -e backend)" data-testid="update-install-cmd" /></Field>
              <Field label="UI build command" hint="Runs in frontend/. Empty = auto (npm install && npm run build)."><Input className="mono" value={buildCmd} onChange={(e) => setBuildCmd(e.target.value)} placeholder="(auto: npm install && npm run build)" data-testid="update-build-cmd" /></Field>
            </div>
          </details>
        )}
        <div className="row" style={{ marginTop: 12 }}>
          <Button variant="primary" icon={Save} loading={saving} onClick={save} data-testid="save-update-settings">Save update settings</Button>
          <span className="muted" style={{ fontSize: 12 }}>Stored in {(settings.home || '~/.salfa')}/config.yaml (section “update”).</span>
        </div>
      </SectionCard>

    </>
  );
}
