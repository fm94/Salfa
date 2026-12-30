/* Landing screen: shown when no task is open. */

import { FolderTree, GitCompareArrows, Plus, ShieldCheck, Sparkles, Zap } from 'lucide-react';
import { SalfaMark } from './SalfaMark';
import { Button } from './ui';

export function Landing({ onNewTask }: { onNewTask: () => void }) {
  return (
    <div className="landing" data-testid="landing">
      <div className="landing__glow" />
      <div className="landing__inner">
        <div className="landing__mark">
          <SalfaMark size={62} />
        </div>
        <h1 className="landing__title">Welcome to <span>Salfa</span></h1>
        <p className="landing__sub">
          A cache-first coding agent. Start a task in a project folder, steer it while it works, review every hunk it changed — and let it learn your preferences as you go.
        </p>
        <div className="landing__actions">
          <Button variant="primary" size="lg" icon={Plus} onClick={onNewTask} data-testid="landing-new-task">New task</Button>
        </div>
        <div className="landing__points">
          <span><Zap size={13} /> Frozen prompt epochs for high prompt-cache reuse</span>
          <span><FolderTree size={13} /> Code preview + per-hunk review</span>
          <span><GitCompareArrows size={13} /> Branch, stash &amp; history diffing</span>
          <span><ShieldCheck size={13} /> Manual, auto or YOLO approvals</span>
          <span><Sparkles size={13} /> Learns memory &amp; skills</span>
        </div>
      </div>
    </div>
  );
}

export default Landing;
