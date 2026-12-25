"use client";

import {useEffect, useState} from "react";

type Preview = {model:string; answer:string; note:string; evidence:string[]};
type Gap = {id:string; question:string; product:string; origin:string; count:number; weak:boolean; revision:number; context?:Preview|null};

export default function ProductGaps({secret,onReview}:{secret:string;onReview:(id:string)=>void}){
  const [items,setItems]=useState<Gap[]>([]);
  const [active,setActive]=useState("");
  const [revision,setRevision]=useState(0);
  const [question,setQuestion]=useState("");
  const [answer,setAnswer]=useState("");
  const [model,setModel]=useState("");
  const [preview,setPreview]=useState<Preview|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [failed,setFailed]=useState(false);
  const [saved,setSaved]=useState("");
  const url="http://127.0.0.1:18080/api/v1/product-gaps";
  const headers={"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial"};
  useEffect(()=>{
    const controller=new AbortController();
    async function load(){
      try{
        const response=await fetch(url,{headers:{"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial"},signal:controller.signal,cache:"no-store"});
        if(!response.ok) throw Error();
        const data=await response.json();
        if(!controller.signal.aborted){setItems(data);setFailed(false)}
      }catch{if(!controller.signal.aborted)setFailed(true)}
    }
    void load();
    const timer=setInterval(load,15000);
    return ()=>{controller.abort();clearInterval(timer)};
  },[secret]);
  async function saveEdit(){
    setBusy(true);setError("");
    try{
      const response=await fetch(url+"/"+active+"/edit",{method:"POST",headers:{...headers,"Content-Type":"application/json"},
        body:JSON.stringify({question,model,answer,revision})});
      if(!response.ok)throw Error(response.status===409?"其他页面已有更新，你的输入仍保留，请核对后再保存。":"请检查并移除敏感内容后再保存。");
      const result=await response.json();
      setRevision(result.revision);
      const context={model,answer,evidence:[],note:"已保存人工修改，后台不会改写。"};
      setPreview(context);
      setItems(prev=>prev.map(x=>x.id===active?{...x,revision:result.revision,question,context}:x));
    }catch(e){setError(e instanceof Error?e.message:"保存失败")}
    finally{setBusy(false)}
  }
  async function submit(){
    setBusy(true);setError("");
    try{
      const response=await fetch(url+"/"+active,{method:"POST",headers:{...headers,"Content-Type":"application/json"},
        body:JSON.stringify({question:model.trim()&&!question.toLowerCase().replace(/[- ]/g,"").includes(model.trim().toLowerCase().replace(/[- ]/g,""))?
          model.trim()+" · "+question:question,answer,revision})});
      if(!response.ok)throw Error(response.status===422?"请注明产品和适用范围，移除个人信息、猜测或临时交易信息。":"清单已变化，请刷新后重试。");
      const result=await response.json();
      setSaved(result.id);setItems(prev=>prev.filter(x=>x.id!==active));setActive("");setAnswer("");
    }catch(e){setError(e instanceof Error?e.message:"无法提交")}
    finally{setBusy(false)}
  }
  return <section className="my-5 rounded-xl border border-slate-200 bg-white p-5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="font-semibold">待补充知识清单 · {items.length}</h2>
      <span className="text-sm text-teal-800">KTR / KTPocket 优先 · 补充后仍需审核</span>
    </div>
    <p className="mt-2 text-sm text-slate-500">跨日期汇总。请先核对机型，写下可重复使用的解答。这里不会向 QQ 发送消息。</p>
    {failed&&<p role="alert">清单同步失败，请检查小号服务。</p>}
    {saved&&<button className="mt-3 text-teal-800 underline" onClick={()=>onReview(saved)}>已提交待审核，查看这条知识 →</button>}
    <div className="max-h-96 overflow-auto">
    {!failed&&!items.length&&<p className="py-5 text-slate-500">暂无待补充问题</p>}
    {items.map(item=><article key={item.id} className="flex items-center justify-between gap-4 border-b py-3 last:border-0">
      <div><p className="text-xs text-slate-500"><span className="font-semibold text-teal-800">{item.product}</span> · {item.origin} · {item.count} 次 · {item.weak?"已有回答待核实":"暂无可靠回答"}</p>
      <p className="mt-1 break-words">{item.question}</p>
      {item.context&&<p className="mt-1 text-sm text-slate-600">{item.context.model||"机型未确认"} · {item.revision?"已保存人工修改":item.context.answer?"有答复草稿":"缺少可靠答复"}</p>}</div>
      <button className="shrink-0 rounded-lg border px-3 py-2 text-sm disabled:opacity-40" disabled={!!active}
        onClick={()=>{setActive(item.id);setRevision(item.revision);setPreview(item.context??null);setModel(item.context?.model||"");setQuestion(item.question);setAnswer(item.context?.answer||"");setError("");setSaved("")}}>{item.context?"核对草稿":"补充回答"}</button>
    </article>)}
    </div>
    {active&&<div className="mt-3 space-y-3 rounded-lg bg-slate-50 p-4">
      {preview&&<div className="text-sm">
        <p className="font-semibold text-teal-800">{revision?"人工草稿 · 后台已锁定":"豆包上下文复核 · 仅供内部审核"}</p>
        <p className="mt-1 text-amber-900">{preview.note}</p>
        {!!preview.evidence.length&&<details className="mt-2"><summary className="cursor-pointer">查看脱敏依据（{preview.evidence.length}）</summary>
          {preview.evidence.map((text,i)=><blockquote key={i} className="mt-2 border-l-2 border-teal-600 pl-3 break-words">{text}</blockquote>)}</details>}
      </div>}
      <label className="block text-sm">适用机型（确认后写入标准问题）<input className="mt-1 w-full rounded border p-2" maxLength={50} placeholder="缺少依据，可留空" value={model} onChange={e=>setModel(e.target.value)}/></label>
      <label className="block text-sm">标准问题<input className="mt-1 w-full rounded border p-2" value={question} maxLength={255} onChange={e=>setQuestion(e.target.value)}/></label>
      <label className="block text-sm">你的解答<textarea rows={4} maxLength={600} className="mt-1 w-full rounded border p-2" value={answer} onChange={e=>setAnswer(e.target.value)}/></label>
      {error&&<p role="alert" className="text-red-700">{error}</p>}
      <button disabled={busy||!question.trim()} className="mr-3 rounded-lg border border-teal-700 px-4 py-2 text-sm text-teal-800 disabled:opacity-40" onClick={saveEdit}>保存修改</button>
      <button disabled={busy||!question.trim()||!answer.trim()} className="rounded-lg bg-teal-800 px-4 py-2 text-sm text-white disabled:opacity-40" onClick={submit}>提交待审核</button>
      <button className="ml-4 text-sm" disabled={busy} onClick={()=>setActive("")}>取消</button>
    </div>}
  </section>
}
