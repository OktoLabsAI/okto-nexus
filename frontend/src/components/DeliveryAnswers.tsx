import { RotateCcw, X } from 'lucide-react';
import type { AttentionOccurrence, DeliveryAnswer } from '../attentionTypes';
import { attentionActionLabels, deliveryAnswers } from '../attentionPresentation';

/** Both ways out of a message that an agent did not confirm. The element around them uses `useRest`. */
export function DeliveryAnswers({ item, disabled, className = '', onAnswer }: {
  item: AttentionOccurrence; disabled: boolean; className?: string; onAnswer: (answer: DeliveryAnswer) => void;
}) {
  return <div data-rests className="flex flex-wrap gap-2">{deliveryAnswers(item).map(answer => {
    const again = answer === 'send_again', Icon = again ? RotateCcw : X, label = attentionActionLabels[again ? answer : 'dismiss_delivery'];
    return <button key={answer} type="button" className={`btn min-h-11 sm:min-h-0 ${again ? 'btn-primary' : 'btn-secondary'} ${className}`} disabled={disabled} onClick={() => onAnswer(answer)}
      aria-label={item.agent_id ? `${label}: message to ${item.agent_id}` : label}><Icon size={15} aria-hidden="true" />{label}</button>;
  })}</div>;
}
