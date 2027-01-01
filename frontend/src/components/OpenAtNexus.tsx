import {useEffect, useState} from 'react';
import {api} from '../api';

/** What to do for a part of Nexus that opens only at its own computer.
 * Only Nexus knows where it listens: this browser can be on another computer or behind a proxy. */
export function OpenAtNexus() {
  const [address, setAddress] = useState<string | null>();
  useEffect(() => {
    let mounted = true;
    void api.operatorStatus().then(status => {if (mounted) setAddress(status.local_address);}).catch(() => {});
    return () => {mounted = false;};
  }, []);
  return address === undefined ? null : <OpenAt address={address}/>;
}

export function OpenAt({address}: {address: string | null}) {
  return address ? <>If you are there, open <code>{address}</code>. From another computer, use an SSH tunnel.</>
    : <>This Nexus listens only on a network address, so that does not work now. Start it with <code>--host 127.0.0.1</code>, or without <code>--host</code>.</>;
}
