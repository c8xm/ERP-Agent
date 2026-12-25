"use client";

import {useEffect, useState} from "react";

type Preview = {model:string; answer:string; note:string; evidence:string[]};
type Gap = {id:string; question:string; product:string; origin:string; count:number; weak:boolean; revision:number; context?:Preview|null};
type Demand = Gap & {category:string; title:string; level:number; fragments:number; status:string; variants:string[]; last:string};
const categories=["全部","产品咨询","故障反馈","功能建议","购买需求"];

export default function ProductGaps({secret,onReview}:{secret:string;onReview:(id:string)=>void}){
  const [items,setItems]=useState<Gap[]>([]);
  const [topics,setTopics]=useState<Demand[]>([]);
  const [ranking,setRanking]=useState(true);
  const [category,setCategory]=useState("全部");
  const [order,setOrder]=useState("综合优先");
  const [search,setSearch]=useState("");
  const [editing,setEditing]=useState<Demand>();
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
        const report=await fetch(url+"/demands",{headers:{"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial"},signal:controller.signal,cache:"no-store"});
        if(!report.ok)throw Error();
        const ranked=await report.json();
        if(!controller.signal.aborted){setItems(data);setTopics(ranked);setFailed(false)}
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
      setTopics(prev=>prev.map(x=>x.id===active?{...x,revision:result.revision,question,context}:x));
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
      setTopics(prev=>prev.map(x=>x.id===active?{...x,status:"待审核"}:x));
      setSaved(result.id);setItems(prev=>prev.filter(x=>x.id!==active));setActive("");setAnswer("");
    }catch(e){setError(e instanceof Error?e.message:"无法提交")}
    finally{setBusy(false)}
  }
  function open(item:Gap,topic?:Demand){
    setEditing(topic);setActive(item.id);setRevision(item.revision);setPreview(item.context??null);
    setModel(item.context?.model||"");setQuestion(item.question);setAnswer(item.context?.answer||"");setError("");setSaved("");
  }
  const ranked=topics.filter(t=>(category==="全部"||t.category===category)&&
    [t.product,t.question,...t.variants].join(" ").toLowerCase().includes(search.trim().toLowerCase()));
  if(order==="咨询次数")ranked.sort((a,b)=>b.count-a.count||b.level-a.level);
  if(order==="最近提出")ranked.sort((a,b)=>b.last.localeCompare(a.last));
  return <section className="my-5 rounded-xl border border-slate-200 bg-white p-5">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <nav className="flex gap-4">
        <button disabled={!!active} aria-pressed={ranking} className={ranking?"border-b-2 border-teal-700 pb-1 font-semibold":"text-slate-500"} onClick={()=>setRanking(true)}>客户需求排行 · {topics.length}</button>
        <button disabled={!!active} aria-pressed={!ranking} className={!ranking?"border-b-2 border-teal-700 pb-1 font-semibold":"text-slate-500"} onClick={()=>setRanking(false)}>待补充知识清单 · {items.length}</button>
      </nav>
      <span className="text-sm text-teal-800">KTR / KTPocket 优先 · 补充后仍需审核</span>
    </div>
    {ranking&&<div className="mt-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {categories.map(c=><button key={c} aria-pressed={category===c} onClick={()=>setCategory(c)}
          className={"rounded-lg px-3 py-2 "+(category===c?"bg-teal-800 text-white":"bg-slate-100 text-slate-700")}>
          {c} {topics.filter(t=>c==="全部"||t.category===c).reduce((n,t)=>n+t.count,0)} 次</button>)}
        <input aria-label="搜索需求" placeholder="搜索机型或问题" value={search} onChange={e=>setSearch(e.target.value)} className="ml-auto w-44 rounded-lg border px-3 py-2"/>
        <select aria-label="需求排序" className="rounded-lg border p-2" value={order} onChange={e=>setOrder(e.target.value)}>
          {["综合优先","咨询次数","最近提出"].map(o=><option key={o}>{o}</option>)}
        </select>
      </div>
      <p className="my-3 text-xs text-slate-500">同一次提问的碎片合计一次。综合排序按咨询次数乘以相关性权重，明确产品 3、通用掌机 2、其他待核实 1。</p>
      {!active&&<div className="max-h-[28rem] overflow-auto">
        {!ranked.length&&<p className="py-5 text-sm text-slate-500">暂无符合条件的需求</p>}
        {ranked.map((t,i)=><article key={t.id+t.title} className="flex flex-wrap items-center gap-3 border-t py-4">
          <span className="w-6 text-center text-sm tabular-nums text-slate-400">{i+1}</span>
          <div className="min-w-44 flex-1">
            <p className="mb-1 text-xs text-slate-500"><span className="font-semibold text-teal-800">{t.product}</span> · {t.category} · {t.origin} · {new Date(t.last).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",month:"numeric",day:"numeric",hour:"2-digit",minute:"2-digit"})}</p>
            <p className="break-words font-medium">{t.title}</p>
            {t.variants.length>1&&<details className="mt-1 text-sm text-slate-600"><summary className="cursor-pointer">同义问法 · {t.variants.length} 种</summary>{t.variants.map(v=><p key={v}>{v}</p>)}</details>}
          </div>
          <div className="text-right"><strong className="text-teal-800">{t.count} 次</strong><p className="text-xs text-slate-500">{t.fragments} 条消息</p></div>
          {t.status==="待补充"?<button className="rounded-lg border px-3 py-2 text-sm" onClick={()=>open(t,t)}>{t.revision?"继续修改":t.context?.answer?"核对草稿":"补充回答"}</button>:<span className="px-3 text-sm text-teal-800">{t.status}</span>}
        </article>)}
      </div>}
    </div>}
    <p className="mt-2 text-sm text-slate-500">跨日期汇总。请先核对机型，写下可重复使用的解答。这里不会向 QQ 发送消息。</p>
    {failed&&<p role="alert">清单同步失败，请检查小号服务。</p>}
    {saved&&<button className="mt-3 text-teal-800 underline" onClick={()=>onReview(saved)}>已提交待审核，查看这条知识 →</button>}
    {!ranking&&<div className="max-h-96 overflow-auto">
    {!failed&&!items.length&&<p className="py-5 text-slate-500">暂无待补充问题</p>}
    {items.map(item=><article key={item.id} className="flex items-center justify-between gap-4 border-b py-3 last:border-0">
      <div><p className="text-xs text-slate-500"><span className="font-semibold text-teal-800">{item.product}</span> · {item.origin} · {item.count} 次 · {item.weak?"已有回答待核实":"暂无可靠回答"}</p>
      <p className="mt-1 break-words">{item.question}</p>
      {item.context&&<p className="mt-1 text-sm text-slate-600">{item.context.model||"机型未确认"} · {item.revision?"已保存人工修改":item.context.answer?"有答复草稿":"缺少可靠答复"}</p>}</div>
      <button className="shrink-0 rounded-lg border px-3 py-2 text-sm disabled:opacity-40" disabled={!!active}
        onClick={()=>open(item)}>{item.context?"核对草稿":"补充回答"}</button>
    </article>)}
    </div>}
    {active&&<div className="mt-3 space-y-3 rounded-lg bg-slate-50 p-4">
      {editing&&<p className="text-sm text-slate-600">{editing.category} · {editing.title} · 仅提交可复用的产品知识，不填写实时价格、库存或未确认的承诺。</p>}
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
