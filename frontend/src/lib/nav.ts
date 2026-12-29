/* Shared page navigation entries for the desktop sidebar and the phone home menu. */

import { BookOpen, Bot, Brain, Plug, Settings, Wrench } from 'lucide-react';
import type { PageId } from './types';

export const NAV_PAGES: { page: PageId; label: string; icon: typeof Wrench }[] = [
  { page: 'tools', label: 'Tools', icon: Wrench },
  { page: 'mcp', label: 'MCP servers', icon: Plug },
  { page: 'agents', label: 'Agents', icon: Bot },
  { page: 'skills', label: 'Skills', icon: BookOpen },
  { page: 'memory', label: 'Memory & learning', icon: Brain },
  { page: 'settings', label: 'Settings', icon: Settings },
];
