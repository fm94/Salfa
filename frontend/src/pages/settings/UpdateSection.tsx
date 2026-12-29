/* Settings → Update: git checkouts pull + rebuild; binary / wheel installs update from GitHub Releases. */

import { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2, ChevronDown, Download, GitCommitHorizontal, Loader2, RefreshCw, Save, Tag, XCircle,
} from 'lucide-react';
import { api } from '../../lib/api';
import { cls, dateTime, relativeTime } from '../../lib/format';
import { applySettingsPatch } from '../../lib/settings';
import { useStore } from '../../lib/store';
import { Badge, Button, Field, InlineError, Input, Modal, SectionCard, Switch } from '../../components/ui';
import type { UpdateApplyResult, UpdateStatus } from '../../lib/types';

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
  const [applyRes, setApplyRes] = useState<UpdateApplyResult | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [restartMsg, setRestartMsg] = useState('');
  const [resultNote, setResultNote] = useState('');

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
    setApplyRes(null);
    setResultNote('');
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

  const waitForRestart = async () => {
    const started = Date.now();
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => window.setTimeout(r, 1000));
      try {
        const h = await api.health();
        if (h.ok) {
          setRestartMsg('Backend is back — reloading…');
          window.setTimeout(() => window.location.reload(), 700);
          return;
        }
      } catch { /* still restarting */ }
      if (Date.now() - started > 60_000) break;
    }
    setRestartMsg('The backend did not come back within 60 s — check the terminal running `salfa serve` (restart log: ~/.salfa/logs/restart.log).');
  };

  const apply = async () => {
    setConfirming(false);
    setApplying(true);
    setApplyRes(null);
    setRestartMsg('');
    setResultNote('');
    try {
      const res = await api.updateApply(true);
      setApplyRes(res);
      setStatus(res.status);
      useStore.setState({ updateStatus: res.status });
      if (!res.ok) {
        toast('error', 'Update failed', res.error || 'See the step log below.');
      } else {
        toast('success', 'Update applied',
          res.restarting ? 'Restarting Salfa…' : (res.restart_note || 'New version installed.'));
        if (res.restarting) {
          setRestartMsg('Backend is restarting — waiting for it to come back…');
          void waitForRestart();
        } else if (res.restart_note) {
          setResultNote(res.restart_note);
        }
      }
    } catch (err) {
      const msg = (err as Error).message;
      setApplyRes({ ok: false, error: msg, before: '', after: '', steps: [], status: status as UpdateStatus, restarting: false });
      toast('error', 'Update request failed', msg);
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
  const canUpdate = !!status?.can_update && enabled && !applying;
  const ahead = status?.ahead || 0;

  return (
    <>
      <SectionCard
        title="Update Salfa"
        description={isRelease
          ? 'Connected to the GitHub repository. Release installs check the latest published release, verify its SHA-256 checksum and update in place — your tasks, settings and memory in ~/.salfa stay.'
          : 'Pull new commits from this checkout’s git remote, reinstall the Python package, rebuild the web UI and restart the backend. The frontend waits for the server to come back and reloads itself.'}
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

                {status.release_notes && (
                  <details className="advanced" style={{ marginTop: 10 }} data-testid="update-release-notes">
                    <summary><ChevronDown size={14} /> Release notes {status.latest_tag}</summary>
                    <pre className="update-step__out" style={{ marginTop: 8, whiteSpace: 'pre-wrap' }}>{status.release_notes}</pre>
                  </details>
                )}

                <div className="row" style={{ marginTop: 12, gap: 8, flexWrap: 'wrap' }}>
                  <Button
                    variant="primary" icon={RefreshCw} disabled={!canUpdate} loading={applying}
                    onClick={() => setConfirming(true)} data-testid="update-apply"
                    title={!enabled ? 'Self-update is disabled below' : !status.can_update ? UPDATE_REASON[reason] || 'No update to apply' : ''}
                  >
                    {applying ? 'Updating…' : status.auto_restart === false ? 'Update now' : (mode === 'binary' ? 'Update & restart' : 'Update & restart')}
                  </Button>
                  {reason === 'up_to_date' && <span className="muted" style={{ fontSize: 12 }}>Already on the latest release.</span>}
                  {mode === 'binary' && reason === 'update_available' && (
                    <span className="muted" style={{ fontSize: 12 }}>
                      Downloads <span className="mono">{status.asset}</span> from GitHub, verifies SHA-256 and replaces the binary in place.
                    </span>
                  )}
                  {mode === 'package' && reason === 'update_available' && (
                    <span className="muted" style={{ fontSize: 12 }}>
                      Downloads the new wheel from GitHub, verifies SHA-256 and runs <span className="mono">pip install --upgrade</span>.
                    </span>
                  )}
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
                    variant="primary" icon={RefreshCw} disabled={!canUpdate} loading={applying}
                    onClick={() => setConfirming(true)} data-testid="update-apply"
                    title={!enabled ? 'Self-update is disabled below' : !status.can_update ? UPDATE_REASON[reason] || 'No update to apply' : ''}
                  >
                    {applying ? 'Updating…' : status.auto_restart === false ? 'Update now' : 'Update & restart'}
                  </Button>
                  {reason === 'up_to_date' && <span className="muted" style={{ fontSize: 12 }}>Already on the newest commit.</span>}
                  {reason === 'dirty' && <span className="muted" style={{ fontSize: 12 }}>Commit or stash the listed files, then check again.</span>}
                  {reason === 'diverged' && <span className="muted" style={{ fontSize: 12 }}>The local branch has commits the remote doesn’t; update manually with git.</span>}
                </div>
              </>
            )}
          </>
        )}

        {restartMsg && <div className="inline-ok" style={{ marginTop: 10 }} data-testid="update-restart-msg"><Loader2 size={13} className="spin" /><span>{restartMsg}</span></div>}
        {resultNote && <div className="inline-ok" style={{ marginTop: 10 }} data-testid="update-restart-note"><CheckCircle2 size={14} /><span>{resultNote}</span></div>}

        {applyRes && (
          <div className="update-result" data-testid="update-result">
            {applyRes.ok ? (
              <div className="inline-ok"><CheckCircle2 size={14} /><span>Updated {applyRes.before || '—'} → {applyRes.after || '—'}{applyRes.restarting ? ' · restarting the backend' : ''}.</span></div>
            ) : (
              <div className="inline-error"><XCircle size={14} /><span>{applyRes.error || 'Update failed.'}{applyRes.after && applyRes.after !== applyRes.before ? ` (code is at ${applyRes.after}; finish the steps manually if needed)` : ''}</span></div>
            )}
            {applyRes.steps.length > 0 && (
              <div className="update-steps">
                {applyRes.steps.map((s, i) => (
                  <details key={i} className={cls('update-step', s.ok ? 'is-ok' : 'is-fail')} open={!s.ok}>
                    <summary>
                      {s.ok ? <CheckCircle2 size={13} /> : <XCircle size={13} />}
                      <span className="grow">{s.name}</span>
                      <span className="muted">{s.ok ? 'ok' : 'failed'}</span>
                    </summary>
                    {s.output && <pre className="update-step__out">{s.output}</pre>}
                  </details>
                ))}
              </div>
            )}
          </div>
        )}
      </SectionCard>

      <SectionCard
        title="Update settings"
        description={isRelease
          ? 'Release installs follow the latest GitHub Release of this repository. The repository can point at a fork; everything else lives in ~/.salfa/config.yaml.'
          : 'Defaults work for the standard layout (backend/ + frontend/ + a git checkout, remote origin). Override the commands if your setup differs.'}
      >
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

      <Modal
        open={confirming} onClose={() => setConfirming(false)} width={520}
        title={isRelease ? 'Update Salfa?' : 'Update Salfa & restart?'}
        subtitle={status ? (isRelease
          ? `v${status.version} → ${status.latest_tag || 'latest'} (${status.asset || 'release'})`
          : `${status.upstream || status.branch}: ${status.behind} new commit${status.behind === 1 ? '' : 's'} (${status.sha} → ${status.remote_sha || '…'})`) : ''}
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirming(false)}>Cancel</Button>
            <Button variant="primary" icon={RefreshCw} onClick={apply} data-testid="update-confirm">Update now</Button>
          </>
        }
      >
        {isRelease ? (
          <div className="update-confirm">
            <div><b>1.</b> Download <span className="mono">{status?.asset || 'the latest release asset'}</span> from <span className="mono">{status?.latest_tag || 'the latest release'}</span> and verify its SHA-256 against SHA256SUMS.txt.</div>
            <div><b>2.</b> {mode === 'binary'
              ? 'Replace the installed binary in place (the previous binary is kept as a backup until the next update).'
              : 'Upgrade the installed Python package with pip.'}</div>
            <div><b>3.</b> {up.restart ? 'Restart automatically — this window waits for the new version and reloads.' : 'No automatic restart — restart Salfa yourself afterwards.'}</div>
            <div className="muted" style={{ fontSize: 12 }}>Tasks that are running right now will be interrupted and can be continued from their chat after the reload. Your data in ~/.salfa stays untouched.</div>
          </div>
        ) : (
          <div className="update-confirm">
            <div><b>1.</b> <span className="mono">git merge --ff-only</span> to the remote branch (no merge commits; refuses a dirty tree).</div>
            <div><b>2.</b> Reinstall the Python package ({up.install_command ? <span className="mono">{up.install_command}</span> : 'pip/uv editable install of backend/'}).</div>
            <div><b>3.</b> Rebuild the web UI ({up.build_command ? <span className="mono">{up.build_command}</span> : 'npm install && npm run build in frontend/'}).</div>
            <div><b>4.</b> {up.restart ? 'Restart the backend automatically — this page reloads when it is back.' : 'No automatic restart — restart `salfa serve` yourself afterwards.'}</div>
            <div className="muted" style={{ fontSize: 12 }}>Tasks that are running right now will be interrupted and can be continued from their chat after the reload.</div>
          </div>
        )}
      </Modal>
    </>
  );
}
