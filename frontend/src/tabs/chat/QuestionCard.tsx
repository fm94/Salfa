/* Question card for the ask_user tool: option buttons + free text. */

import { useState } from 'react';
import { HelpCircle, Send } from 'lucide-react';
import { useStore } from '../../lib/store';
import type { Question } from '../../lib/types';

export function QuestionCard({ question }: { question: Question }) {
  const answerQuestion = useStore((s) => s.answerQuestion);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (value: string) => {
    const v = value.trim();
    if (!v || busy) return;
    setBusy(true);
    await answerQuestion(question, v);
    setBusy(false);
  };
  return (
    <div className="question" data-testid="question-card">
      <div className="question__head">
        <span className="question__badge"><HelpCircle size={15} /></span>
        <div>
          <div className="question__title">The agent has a question</div>
          <div className="question__sub">Its turn is paused until you answer.</div>
        </div>
      </div>
      <div className="question__text">{question.question}</div>
      {question.options && question.options.length > 0 && (
        <div className="question__options">
          {question.options.map((o) => (
            <button key={o} className="question__option" disabled={busy} onClick={() => submit(o)} data-testid="question-option">
              {o}
            </button>
          ))}
        </div>
      )}
      <form className="question__form" onSubmit={(e) => { e.preventDefault(); void submit(text); }}>
        <input
          className="input grow" placeholder="Type your answer…" value={text} onChange={(e) => setText(e.target.value)}
          disabled={busy} data-testid="question-input" autoFocus
        />
        <button type="submit" className="btn btn--primary btn--sm" disabled={busy || !text.trim()} data-testid="question-send">
          <Send size={13} /> Answer
        </button>
      </form>
    </div>
  );
}
