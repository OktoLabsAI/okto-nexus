import type {ReactNode} from 'react';
import {Plus} from 'lucide-react';
import {AgentAvatar} from './AgentAvatar';
import {OpenAtNexus} from './OpenAtNexus';

/** What a page says while there is no agent. Without `onCreate`, this browser may not open terminals. */
export const FirstAgent = ({children, onCreate}: {children: ReactNode; onCreate?: () => void}) => <div className="panel mx-auto mt-10 max-w-md p-8 text-center">
  <div className="mb-3 flex justify-center gap-2" aria-hidden="true"><AgentAvatar agent={{id: 'a', color: '#0ea5e9', avatar: 'face:hub'}} size={44}/>
    <AgentAvatar agent={{id: 'b', color: '#8b5cf6', avatar: 'face:okto'}} size={56}/><AgentAvatar agent={{id: 'c', color: '#f97316', avatar: 'face:visor'}} size={44}/></div>
  <h2 className="font-semibold">Create your first agent</h2>
  <p className="mb-5 mt-1 text-sm text-surface-500">{children}</p>
  {onCreate ? <button className="btn btn-primary" onClick={onCreate}><Plus size={15}/>New agent</button>
    : <p className="text-sm">Terminals open only on the computer of Nexus. <OpenAtNexus/></p>}</div>;
