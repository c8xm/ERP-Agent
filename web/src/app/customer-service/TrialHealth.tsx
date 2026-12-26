"use client";

import {useEffect,useState} from "react";

type Health={state:string; checked?:number; nap?:boolean; counter?:boolean; listener?:boolean; lag?:boolean;
  lastPrivate?:number;lastGroup?:number;inbound?:Record<string,Record<string,number>>;
  private_audit?:{checked:number;history:number;boot:number;received:number;unavailable:number;total:number;pending:number};
  audit?:{received:number;eligible:number;recovered_before:number};
  last?:number; forwarded?:number; login?:number; sync?:number; external?:number};
const url="http://127.0.0.1:18080/api/v1/trial-health";
const labels:Record<string,string>={
  checking:"正在检测",receiving:"近期已收件",connected_idle:"连接存在，近 5 分钟未收件",
  login_pending:"等待登录",scan:"等待扫码",suspect:"连接中断，等待复查",
  offline:"小号已掉线",stopped:"QQ 容器未运行",unknown:"无法确认在线状态",failed:"无法连接本机监听服务"
};
function clock(value?:number){
  return value?new Date(value*1000).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false}):"暂无记录";
}
function state(value?:boolean){return value===undefined?"待确认":value?"运行中":"异常"}
function headers(secret:string){return {"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial"}}

export default function TrialHealth({secret}:{secret:string}){
  const [data,setData]=useState<Health>({state:"checking"});
  const [show,setShow]=useState(false);
  const [qr,setQR]=useState("");
  const [confirm,setConfirm]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const online=["receiving","connected_idle"].includes(data.state);
  const alarm=["offline","stopped","failed","unknown"].includes(data.state)||data.listener===false||data.counter===false||data.lag;
  const canRestart=["offline","stopped"].includes(data.state)&&data.counter;
  useEffect(()=>{
    const controller=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    async function refresh(){
      try{
        const r=await fetch(url,{headers:headers(secret),cache:"no-store",signal:controller.signal});
        if(!r.ok)throw Error();
        const value:Health=await r.json();
        if(!controller.signal.aborted){
          setData(value);
          if(["receiving","connected_idle"].includes(value.state)){setShow(false);setConfirm(false);setError("")}
        }
      }catch{if(!controller.signal.aborted)setData({state:"failed"})}
      if(!controller.signal.aborted)timer=setTimeout(refresh,show?3000:10000);
    }
    void refresh();
    return ()=>{controller.abort();clearTimeout(timer)};
  },[secret,show]);
  useEffect(()=>{
    if(!show)return;
    const controller=new AbortController();
    let blob="",timer:ReturnType<typeof setTimeout>;
    async function read(){
      let next="";
      try{
        const r=await fetch(url+"/qr",{headers:headers(secret),cache:"no-store",signal:controller.signal});
        if(r.ok&&r.headers.get("content-type")==="image/png"){
          const image=await r.blob();
          if(!controller.signal.aborted)next=URL.createObjectURL(image);
        }
      }catch{}
      if(controller.signal.aborted)return;
      if(blob)URL.revokeObjectURL(blob);
      blob=next;setQR(next);timer=setTimeout(read,2500);
    }
    void read();
    return ()=>{controller.abort();clearTimeout(timer);if(blob)URL.revokeObjectURL(blob);setQR("")};
  },[secret,show]);
  async function restart(){
    setBusy(true);setError("");
    try{
      const r=await fetch(url+"/relogin",{method:"POST",headers:headers(secret)});
      if(!r.ok)throw Error();
      setData({state:"login_pending"});setShow(true);
    }catch{setError("未能重新登录，请先核对小号状态。")}
    finally{setConfirm(false);setBusy(false)}
  }
  return <section className={"my-5 rounded-xl border p-5 "+(alarm?"border-red-300 bg-red-50":"border-slate-200 bg-white")}>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="font-semibold">QQ 小号 · 连接检测</h2>
      <strong role={alarm?"alert":"status"} className={alarm?"text-red-800":data.state==="receiving"?"text-teal-800":"text-amber-800"}>
        {labels[data.state]||"状态未知"}{data.listener===false?" · 本地监听异常":data.counter===false?" · 转发中断":data.lag?" · 收件与转发时间不一致":""}
      </strong>
    </div>
    <div className="my-3 grid gap-3 text-sm sm:grid-cols-3">
      <span>QQ 容器 · {state(data.nap)}</span><span>消息转发 · {state(data.counter)}</span><span>本地监听 · {state(data.listener)}</span>
      <span>最近登录 · {clock(data.login)}</span><span>QQ 收件 · {clock(data.last)}</span><span>本次监听收件 · {clock(data.forwarded)}</span>
      <span>最近私聊 · {clock(data.lastPrivate)}</span><span>最近群聊 · {clock(data.lastGroup)}</span>
      <span>本次监听私聊 · {Object.values(data.inbound?.private||{}).reduce((a,b)=>a+b,0)} 条，去重 {data.inbound?.private?.duplicate||0} 条</span>
    </div>
    {data.private_audit&&<p className="text-sm text-slate-700">
      测试好友私聊核对 · {clock(data.private_audit.checked)} · 历史接口 {data.private_audit.history} 条 · 接收日志 {data.private_audit.boot} 条 · 本轮累计补采 {data.private_audit.total} 条，仅人工核对。
      {!!data.private_audit.unavailable?"部分来源不可用，无法确认是否漏收。":!data.private_audit.received?"两个来源均未找到本轮可用文本。":""}
    </p>}
    <p className="text-xs text-slate-600">北京时间 · 检测于 {clock(data.checked)} · 每分钟复查。连接存在时仍需以实际收件为准。</p>
    {data.audit&&<p className={"mt-2 text-sm "+(data.audit.eligible?"text-amber-900":"text-slate-600")}>
      登录同步对账 · 群记录 {data.audit.received} 条 · 已补采 {data.audit.recovered_before} 条 · 疑似遗漏 {data.audit.eligible} 条
    </p>}
    {alarm&&<p className="mt-2 text-sm text-red-800">实时接收可能中断。请先检查 Docker 与监听服务，再按提示登录。</p>}
    {!online&&<div className="mt-3 space-x-3 text-sm">
      <button className="rounded-lg border bg-white px-3 py-2" onClick={()=>setShow(!show)}>{show?"隐藏二维码":"打开扫码入口"}</button>
      {canRestart&&!confirm&&<button className="text-red-800 underline" onClick={()=>setConfirm(true)}>重新登录小号</button>}
      {canRestart&&confirm&&<div className="mt-2">仅重启小号容器，当前会话和临时日志将丢失，需重新扫码。
        <button disabled={busy} className="mx-3 rounded bg-red-800 p-2 text-white" onClick={restart}>确认重启</button>
        <button disabled={busy} onClick={()=>setConfirm(false)}>取消</button></div>}
      {error&&<p role="alert">{error}</p>}
      {show&&<div className="mt-3">{qr?<><img width="240" height="240" alt="仅限当前测试小号扫码登录" src={qr}/><p>仅用测试小号扫码，请勿转发。</p></>:<p>暂无有效二维码。登录启动后自动刷新。</p>}</div>}
    </div>}
  </section>
}
