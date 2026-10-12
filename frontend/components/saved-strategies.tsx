"use client";
import { useEffect, useRef, useState } from 'react';
import { api } from '../lib/api';
import { errorMessage } from '../lib/format';
import { Panel } from './ui/panel';
export type SavedStrategy = {id:string;name:string;mode:'single'|'pair';definition:Record<string,unknown>};
type CatalogEntry = {kind:string;mode:'single'|'pair';parameters:Record<string,unknown>};
const isObject = (value:unknown):value is Record<string,unknown> => value !== null && typeof value === 'object' && !Array.isArray(value);
const isMode = (value:unknown) => value === 'single' || value === 'pair';
function readSaved(value:unknown):SavedStrategy[] {
  if (!isObject(value) || !Array.isArray(value.saved)) {
    throw new Error('Saved strategies are unavailable. Restart the Flask API with the current code and reload this page.');
  }
  if (!value.saved.every(item=>isObject(item) && typeof item.id==='string' && typeof item.name==='string' && isMode(item.mode) && isObject(item.definition))) {
    throw new Error('The API returned invalid saved strategies. Reload the page or check the Flask API.');
  }
  return value.saved as SavedStrategy[];
}
function readCatalog(value:unknown):CatalogEntry[] {
  if (!isObject(value) || !Array.isArray(value.catalog) || !value.catalog.every(item=>isObject(item) && typeof item.kind==='string' && isMode(item.mode) && isObject(item.parameters))) {
    throw new Error('The strategy catalog is unavailable. Restart the Flask API with the current code and reload this page.');
  }
  return value.catalog as CatalogEntry[];
}
export function SavedStrategyPicker({value,onChange,mode,disabled=false,initialId}:{value:string;onChange:(value:SavedStrategy|null)=>void;mode?:'single'|'pair';disabled?:boolean;initialId?:string|null}) {
  const [items,setItems]=useState<SavedStrategy[]>([]);const [error,setError]=useState('');
  useEffect(()=>{let active=true;void api<unknown>('v1/strategies').then(r=>{const items=readSaved(r);if(active)setItems(items);}).catch(e=>{if(active)setError(errorMessage(e));});return()=>{active=false;};},[]);
  const applied=useRef(false);
  // Preselect once when both the requested ID and the list are available.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(()=>{if(applied.current||!initialId||!items.length)return;const initial=items.find(i=>i.id===initialId);applied.current=true;if(initial)onChange(initial);},[initialId,items]);
  return <><label>Saved strategy<select disabled={disabled} value={value} onChange={e=>onChange(items.find(i=>i.id===e.target.value)||null)}><option value="">Use built-in settings</option>{items.filter(i=>!mode||i.mode===mode).map(i=><option key={i.id} value={i.id}>{i.name} · {i.mode}</option>)}</select></label>{error&&<p role="alert" className="error">{error}</p>}</>;
}
export function StrategyLibrary() {
  const [name,setName]=useState('My trend strategy');
  const [definition,setDefinition]=useState(JSON.stringify({kind:'moving_average',parameters:{fast:10,slow:30}},null,2));
  const [catalog,setCatalog]=useState<CatalogEntry[]>([]);
  const [saved,setSaved]=useState<SavedStrategy[]>([]);const [message,setMessage]=useState('');const [busy,setBusy]=useState(false);
  useEffect(()=>{let active=true;void api<unknown>('v1/strategies').then(r=>{const catalog=readCatalog(r);const saved=readSaved(r);if(active){setCatalog(catalog);setSaved(saved);}}).catch(e=>{if(active)setMessage(errorMessage(e));});return()=>{active=false;};},[]);
  async function save(){setBusy(true);setMessage('');try{const response=await api<unknown>('v1/strategies',{method:'POST',body:JSON.stringify({name,definition:JSON.parse(definition)})});const result=readSaved({saved:[response]})[0];setSaved(items=>[result,...items]);setMessage('Strategy saved. Available in the backtest lab and portfolio.');}catch(e){setMessage(errorMessage(e));}finally{setBusy(false);}}
  return <Panel title="Strategy builder" className="strategy-doc builder"><p className="fineprint">Save a named parameter set or combine single-instrument strategies. “all” requires every component to be invested; “any” uses an invested component. Both wait for every component to warm up. Saving here creates a new strategy. Edit or delete existing definitions in Library › Manage objects; completed runs retain their original definition.</p><form className="form-body" onSubmit={e=>{e.preventDefault();void save();}}><label>Strategy name<input required maxLength={80} value={name} onChange={e=>setName(e.target.value)}/></label><label>Start from template<select key={catalog.length} defaultValue="moving_average" onChange={e=>{const item=catalog.find(c=>c.kind===e.target.value);setDefinition(JSON.stringify(item?{kind:item.kind,parameters:item.parameters}:{kind:'combine',operator:'all',children:[{kind:'moving_average',parameters:{fast:10,slow:30}},{kind:'donchian',parameters:{lookback:20}}]},null,2));}}>{catalog.map(c=><option key={c.kind} value={c.kind}>{c.kind} · {c.mode}</option>)}<option value="combine">Combine strategies</option></select></label><label>Strategy definition JSON<textarea rows={12} required value={definition} onChange={e=>setDefinition(e.target.value)} spellCheck={false}/></label><button className="primary" disabled={busy}>Save strategy</button><p role="status">{message}</p></form><h3>Saved definitions</h3><ul>{saved.map(s=><li key={s.id}><button className="secondary" onClick={()=>{setName(s.name);setDefinition(JSON.stringify(s.definition,null,2));}}>{s.name} · {s.mode} · {s.id.slice(0,8)}</button></li>)}</ul></Panel>;
}
