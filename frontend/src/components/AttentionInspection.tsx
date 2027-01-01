import {useEffect, useMemo, useRef, useState} from 'react';
import {api, type MessageRow, type RuntimeMaintenanceInspection, type RuntimeOperationRow} from '../api';
import type {AttentionAction, AttentionOccurrence, DeliveryAnswer} from '../attentionTypes';
import {alreadySettled, deliveryOutcome} from '../attentionController';
import {attentionTarget, readAttentionReference, type AttentionTarget} from '../attentionNavigation';
import {attentionDescription, deliveryAnswers} from '../attentionPresentation';
import {ApprovalInspection} from '../views/ApprovalsView';
import {HandoffInspection} from '../views/HandoffsView';
import {AgentActionModal} from './AgentActionModal';
import {DeliveryAnswers} from './DeliveryAnswers';
import {HomeExecutionInspection,HomeSessionControls} from './home/HomeExecutionInspection';
import {MessageDetail} from './MessageDetailModal';
import {RuntimePolicy} from './RuntimePolicy';
import {RuntimeRecovery} from './RuntimeRecovery';
import {ExternalObservationInspection} from './ExternalObservations';
import {HomeSessionInspection} from './home/HomeSessionInspection';
import {Markdown} from './Markdown';
import {messageContent} from '../chatPresentation';
import {useRest} from '../rest';
import {formatTime} from '../timeFormat';

export function AttentionInspection({item, action, onClose, onChanged, refreshKey}: {
  item: AttentionOccurrence; action: AttentionAction; onClose: () => void; onChanged: () => void; refreshKey?: string;
}) {
  const target = useMemo(() => attentionTarget(item, action), [item, action]);
  return <AgentActionModal title={deliveryAnswers(item).length > 0 ? `Message to ${item.agent_id ?? 'an agent'}` : 'Attention · original record'} wide onClose={onClose} testId="attention-inspection">
    <CanonicalInspection target={target} item={item} action={action} onClose={onClose} onChanged={onChanged} refreshKey={refreshKey} />
  </AgentActionModal>;
}

/** The person reads the message here, so both answers are here too. `over`: it does not wait any more. */
function UnconfirmedDelivery({item, over, onChanged}: {item: AttentionOccurrence; over: boolean; onChanged: () => void}) {
  const [busy, setBusy] = useState(false), box = useRef<HTMLElement>(null);
  const [outcome, setOutcome] = useState<{text: string; problem: boolean} | null>(null);
  useRest(box);
  const answer = async (action: DeliveryAnswer) => {
    setBusy(true);setOutcome(null);
    let error: unknown;
    try {await api.attentionDelivery(item.attention_id, {action, source_revision: item.source_revision});}
    catch (failure) {error = failure;}
    setOutcome({text: deliveryOutcome(action, item.agent_id, '', error), problem: !!error && !alreadySettled(error)});
    setBusy(false);onChanged();
  };
  const ended = outcome ? !outcome.problem : over && !busy;
  return <section ref={box} aria-label="Message without a confirmation" className="rounded-lg bg-surface-100 p-3 text-sm dark:bg-surface-800">
    {!ended && <><p>{attentionDescription(item).reason}</p>
      <div className="mt-3"><DeliveryAnswers item={item} disabled={busy} onAnswer={action => void answer(action)}/></div></>}
    <p role="status" className={outcome?.problem ? 'mt-3 text-red-700 dark:text-red-300' : ''}>{outcome?.text ?? (ended ? 'This does not wait any more.' : '')}</p>
  </section>;
}

/** Shared canonical controls; containers never manufacture an Attention occurrence. */
export function CanonicalInspection({target, item, action, onClose, onChanged, refreshKey, contextual=true, suppressOutput=false, showRetainedResult}: {
  target: AttentionTarget; item?: AttentionOccurrence; action?: AttentionAction;
  onClose: () => void; onChanged: () => void; refreshKey?: string;
  contextual?: boolean;
  suppressOutput?: boolean;
  showRetainedResult?: boolean;
}) {
  const targetKey = JSON.stringify(target);
  const [message, setMessage] = useState<MessageRow | null>(null);
  const [maintenance, setMaintenance] = useState<RuntimeMaintenanceInspection | null>(null);
  const [delivery, setDelivery] = useState<RuntimeOperationRow | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  useEffect(() => {setMessage(null);setMaintenance(null);setDelivery(null);setError('');}, [targetKey]);
  useEffect(() => {
    const controller = new AbortController();
    if (!['message', 'maintenance', 'delivery'].includes(target.kind)) return () => controller.abort();
    setLoading(true);setError('');
    void (async () => {
      try {
        const response = await readAttentionReference(api, target, controller.signal);
        if (controller.signal.aborted) return;
        if (response.kind === 'message') setMessage(response.record);
        if (response.kind === 'maintenance') setMaintenance(response.record);
        if (response.kind === 'delivery') setDelivery(response.record);
      } catch (failure) {
        if (!controller.signal.aborted) {setMessage(null);setMaintenance(null);setDelivery(null);setError((failure as Error).message);}
      } finally {if (!controller.signal.aborted) setLoading(false);}
    })();
    return () => controller.abort();
  }, [targetKey, refreshKey]);
  const authority = action === 'review_authority';
  const recovery = action === 'inspect_recovery' && item?.kind === 'runtime_recovery_attention';
  const unconfirmed = item && deliveryAnswers(item).length > 0 ? item : null;
  return <div className="space-y-4 min-w-0" data-contextual-inspection={contextual||undefined}>
      {item && !unconfirmed && target.kind !== 'external_observation' && <p className="text-xs text-surface-500 break-all">{item.source_type} · {item.source_id}</p>}
      {unconfirmed && <UnconfirmedDelivery key={unconfirmed.attention_id} item={unconfirmed} onChanged={onChanged}
        over={!!message?.deliveries.some(row => row.delivery_id === unconfirmed.source_id && row.status !== 'parked')}/>}
      {target.kind === 'unavailable' && <p role="status">{target.reason}</p>}
      {loading && <p role="status">Loading canonical record…</p>}
      {error && <p role="alert">{error}</p>}
      {target.kind === 'session' && (suppressOutput
        ? <details><summary className="cursor-pointer">Session controls</summary>
            <HomeSessionControls key={targetKey} context={target.context}/></details>
        : <HomeSessionInspection key={targetKey} context={target.context}
            technicalControls={<HomeSessionControls context={target.context}/>}/>)}
      {target.kind === 'connection' && <section aria-label="Connection context" className="space-y-2 text-sm">
        <h3 className="font-semibold">Connection · Read only</h3>
        <p>This connection can be inspected here. Individual reconnection is unavailable.</p>
        <dl>{(['agent_id','workspace_id','executor_id','binding_id','workspace_binding_id'] as const).map(key=><div key={key}>
          <dt className="text-surface-500">{key.replaceAll('_',' ')}</dt><dd className="break-all">{target.context[key]}</dd>
        </div>)}</dl>
      </section>}
      {target.kind === 'external_observation' && <ExternalObservationInspection key={targetKey} target={target} refreshKey={refreshKey}
        completionEpisode={item?.kind === 'external_completion_unseen' ? item.external_observation : undefined} />}
      {target.kind === 'approval' && <ApprovalInspection key={targetKey} approvalId={target.id} workspace={target.workspace}
        allowDecision={target.decide && item?.freshness === 'current' && item.resolution === 'open'} onChanged={onChanged} refreshKey={refreshKey} />}
      {target.kind === 'handoff' && <HandoffInspection key={targetKey} handoffId={target.id} workspace={target.workspace}
        allowVerify={target.verify && item?.freshness === 'current' && item.resolution === 'open'} onChanged={onChanged} refreshKey={refreshKey} />}
      {target.kind === 'execution' && <HomeExecutionInspection key={targetKey} target={target} refreshKey={refreshKey}
        suppressOutput={suppressOutput} showRetainedResult={showRetainedResult}/>}
      {target.kind === 'message' && message?.message_id === target.id && (unconfirmed ? <>
        <section aria-label="Message"><p className="break-words text-xs text-surface-500 dark:text-surface-400">From {message.from_agent_id === 'operator' ? 'you' : message.from_agent_id} · {formatTime(message.created_at)}</p>
          <div className="mt-2 text-sm"><Markdown text={messageContent(message).text || message.subject || 'A message without text'}/></div></section>
        <details className="text-xs text-surface-500 dark:text-surface-400"><summary className="cursor-pointer">Technical details</summary><div className="mt-4"><MessageDetail message={message}/></div></details>
      </> : <MessageDetail message={message} />)}
      {target.kind === 'delivery' && delivery?.operation_id === target.operation && <section aria-label="Canonical delivery operation" className="space-y-2 text-sm">
        <h3 className="font-semibold">Delivery operation · {delivery.state}</h3>
        <p className="break-all">{delivery.operation_id}</p><p>{delivery.reason || 'No diagnostic reason recorded.'}</p>
        <pre className="text-xs whitespace-pre-wrap break-all">{JSON.stringify(delivery, null, 2)}</pre>
      </section>}
      {target.kind === 'maintenance' && maintenance?.maintenance?.maintenance_id === target.id && <section aria-label="Canonical maintenance receipt" className="space-y-2 text-sm">
        <h3 className="font-semibold">Cleanup · {maintenance.maintenance?.status}</h3>
        <p>The productive result succeeded. This receipt concerns cleanup only.</p>
        <pre className="text-xs whitespace-pre-wrap break-all">{JSON.stringify(maintenance.maintenance, null, 2)}</pre>
        <h4 className="font-semibold">Retained result metadata</h4>
        <pre className="text-xs whitespace-pre-wrap break-all">{JSON.stringify(maintenance.results, null, 2)}</pre>
      </section>}
      {(authority || recovery) && item?.agent_id && target.kind !== 'unavailable' && <section className="border-t border-surface-200 dark:border-surface-700 pt-4 space-y-4">
        <RuntimePolicy key={item.agent_id} agentId={item.agent_id} onUpdated={() => onChanged()} />
        {recovery && <RuntimeRecovery key={item.agent_id} agentId={item.agent_id} onChanged={onChanged} />}
      </section>}
      {(authority || recovery) && !item?.agent_id && <p role="status">The exact agent reference for policy or recovery is unavailable.</p>}
    </div>;
}
