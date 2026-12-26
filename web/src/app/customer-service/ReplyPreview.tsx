"use client";

import {useEffect,useState} from "react";

type Result={decision:string;reason:string;answer:string};
type Info={approved:number;examples:string[]};
const url="http://127.0.0.1:18080/api/v1/reply-preview";
const names:Record<string,string>={match:"符合自动回复条件",human:"转人工",draft:"仅草稿",ignore:"不回复"};

export default function ReplyPreview({secret,documents}:{secret:string;documents:number}){
  const [info,setInfo]=useState<Info>();
  const [question,setQuestion]=useState("");
  const [scene,setScene]=useState("private");
  const [result,setResult]=useState<Result>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState(false);
  useEffect(()=>{
    const c=new AbortController();
    fetch(url,{signal:c.signal,cache:"no-store",headers:{"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial"}})
      .then(r=>{if(!r.ok)throw Error();return r.json()})
      .then(v=>{if(!c.signal.aborted)setInfo(v)})
      .catch(()=>{if(!c.signal.aborted)setInfo(undefined)});
    return ()=>c.abort();
  },[secret,documents]);
  async function run(){
    setBusy(true);setResult(undefined);setError(false);
    try{
      const r=await fetch(url,{method:"POST",headers:{"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial","Content-Type":"application/json"},
        body:JSON.stringify({question,group:scene!=="private",mentioned:scene==="at"})});
      if(!r.ok)throw Error();
      setResult(await r.json());
    }catch{setError(true)}finally{setBusy(false)}
  }
  return <section className="my-4 rounded-2xl border bg-white p-5 text-sm text-slate-800">
    <div className="flex flex-wrap items-center gap-3"><h2 className="font-semibold">自动回复预演</h2>
      <span className="rounded-full bg-teal-50 px-3 py-1 text-xs text-teal-800">仅预演 · 不发送</span>
      {info&&<span className="ml-auto text-slate-500">已审核问答 {info.approved} 条</span>}</div>
    <p className="my-3 text-slate-600">只测试问题匹配。实际发送还需校验账号、允许名单、人工接管和回复间隔。预演不会写入聊天记录或调用豆包。</p>
    {info?.approved===0&&<p className="mb-3 text-amber-800">当前没有已审核的问答。先在知识审核中确认答案，再测试命中。</p>}
    <div className="flex flex-wrap gap-2">
      <select aria-label="预演会话" disabled={busy} value={scene} className="rounded-lg border p-2" onChange={e=>{setScene(e.target.value);setResult(undefined)}}>
        <option value="private">好友私聊</option><option value="at">群聊 @ 小号</option><option value="group">普通群聊</option>
      </select>
      <input aria-label="预演问题" disabled={busy} value={question} onChange={e=>{setQuestion(e.target.value);setResult(undefined)}} maxLength={500} placeholder="输入客户问题，避免填写个人资料" className="min-w-0 grow rounded-lg border p-3"/>
      <button type="button" disabled={busy||!question.trim()} className="rounded-lg bg-teal-800 px-5 py-3 text-white disabled:opacity-50" onClick={run}>{busy?"判断中":"预演回复"}</button>
    </div>
    <div className="mt-3 flex flex-wrap gap-2">
      {[...(info?.examples.slice(0,2)??[]),"掌机外壳是什么材质？","我想申请退款"].map((q,i)=><button type="button" disabled={busy} key={i} onClick={()=>{setQuestion(q);setResult(undefined)}} className="max-w-full truncate rounded-lg bg-slate-100 px-3 py-2 text-xs">{q}</button>)}
    </div>
    {error&&<p role="alert">无法预演，请检查试用服务和工作台连接。</p>}
    {result&&<div role="status" className="mt-3 rounded-lg bg-slate-50 p-4">
      <strong>{names[result.decision]}</strong> · {result.reason}
      {result.answer&&<p className="mt-2 whitespace-pre-wrap">{result.answer}</p>}
    </div>}
  </section>
}
