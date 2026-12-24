"use client";

import { useEffect, useState } from "react";

type Topic = {question:string; product:string; category:string; time:string;
  answers?: {source:string; status:string; answer:string; score:number}[]};
type Report = {day:string; total:number; counts:Record<string,number>; reviews:Record<string,number>;
  waiting:number; open_count:number; open_items:Topic[]; threads:Topic[]};

export default function GroupReport({secret,onReview}:{secret:string;onReview:()=>void}){
  const [day,setDay]=useState("");
  const [report,setReport]=useState<Report>();
  const [failed,setFailed]=useState(false);
  const [pool,setPool]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    async function reload(){
      try{
        const r=await fetch("http://127.0.0.1:18080/api/v1/group-report"+(day?"?day="+day:""),{
          headers:{"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial"},cache:"no-store",signal:controller.signal});
        if(!r.ok) throw Error();
        const body=await r.json();
        if(!controller.signal.aborted){setReport(body);setFailed(false)}
      }catch{if(!controller.signal.aborted)setFailed(true)}
    }
    void reload();
    const timer=setInterval(reload,15000);
    return ()=>{controller.abort();clearInterval(timer)};
  },[secret,day]);
  const rows=report?(pool?report.open_items:report.threads):[];
  return <section className="my-5 rounded-xl border border-slate-200 bg-white p-5">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-semibold">群聊学习日报 <span className="text-sm font-normal text-slate-500">北京时间</span></h2>
      <div className="flex gap-3 items-center">
        <input aria-label="日报日期" className="border rounded-lg p-2 text-sm" type="date" value={day||report?.day||""}
          onChange={e=>{setReport(undefined);setPool(false);setDay(e.target.value)}}/>
        <button className="text-sm text-teal-800" onClick={()=>{setDay("");setPool(false)}}>今天</button>
      </div>
    </header>
    {failed&&<p role="alert" className="text-amber-800">日报更新失败，请检查小号服务。</p>}
    {report&&<>
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-4 my-5">
      {[["已分析",report.total],["发现问题",report.counts.Q],["待审核",report.reviews.pending],
        ["已通过",report.reviews.approved],["未证实传闻",report.counts.R]].map(([label,n])=>
        <div key={label} className="border-l-2 border-teal-600 pl-3"><p className="text-sm text-slate-600">{label}</p>
        <strong className="text-xl">{n||0}</strong></div>)}
      </div>
      <p className="text-sm text-slate-600">按群消息日期统计，审核状态实时更新。无关 {report.counts.X||0} 条，隐私或敏感过滤 {report.counts.blocked||0} 条。当前待分析 {report.waiting} 条。</p>
      <div className="flex gap-4 items-center flex-wrap mt-5 border-b pb-3 text-sm">
        <button aria-pressed={!pool} className={!pool?"text-teal-800 font-semibold":""} onClick={()=>setPool(false)}>当日问题与回答</button>
        <button aria-pressed={pool} className={pool?"text-teal-800 font-semibold":""} onClick={()=>setPool(true)}>全部未解答 ({report.open_count})</button>
        <button className="ml-auto text-teal-800" onClick={onReview}>打开知识审核 →</button>
      </div>
      <div className="max-h-96 overflow-auto">
      {!rows.length&&<p className="text-sm py-6 text-slate-500">{pool?"暂无未解答问题":"当天暂未发现可学习的问题"}</p>}
      {rows.map((row,i)=><article key={i} className="border-b last:border-0 py-4">
        <p className="text-xs text-slate-500">{row.time} · {row.product} · {row.category}</p>
        <p className="font-medium my-2 break-words">{row.question}</p>
        {!row.answers?.length&&<span className="text-sm text-amber-800">等待可靠回答</span>}
        {row.answers?.map((a,j)=><div key={j} className="mt-2 p-3 bg-slate-50 rounded-lg text-sm">
          <span className="text-teal-800">{a.source} · 来源权重 {a.score.toFixed(2)} · {a.status==="approved"?"已通过":"待审核"}</span>
          <p className="mt-1 break-words">{a.answer}</p>
        </div>)}
      </article>)}
      </div>
      {rows.length===50&&<p className="text-xs text-slate-500">显示最近 50 个问题</p>}
    </>}
  </section>
}
