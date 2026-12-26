/* Page router for the bottom navigation. */

import { AgentsPage } from './AgentsPage';
import { McpPage } from './McpPage';
import { MemoryPage } from './MemoryPage';
import { SettingsPage } from './SettingsPage';
import { SkillsPage } from './SkillsPage';
import { ToolsPage } from './ToolsPage';
import type { PageId } from '../lib/types';

export function Pages({ page, param }: { page: PageId; param?: string }) {
  switch (page) {
    case 'tools': return <ToolsPage />;
    case 'mcp': return <McpPage />;
    case 'agents': return <AgentsPage param={param} />;
    case 'skills': return <SkillsPage />;
    case 'memory': return <MemoryPage param={param} />;
    case 'settings': return <SettingsPage section={param} />;
    default: return null;
  }
}

export default Pages;
