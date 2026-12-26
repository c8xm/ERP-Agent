"use client";

import {useEffect, useState} from "react";

type Day = {tokens:number; held:number; low:number|null; high:number|null; failed:number; ok:number};
type Report = {
  status:string; retry:string|null; success:string|null; budget:number; used:number;
  low_budget:boolean; days:Record<string,Day>;
  backlog:{messages:number; topics:number; expires:string|null};
};
const labels:Record<string,string> = {
  overdue:"豆包账户欠费，请在火山引擎结清账单",
  auth:"鉴权失败，请检查 API Key", forbidden:"无访问权限，请检查模型授权",
  limited:"调用限流，正在等待重试", server:"服务端异常", network:"网络异常或请求超时",
  invalid:"请求被拒绝，请检查模型和参数", malformed:"返回内容异常", failed:"上次调用失败，原因未记录",
  waiting:"等待首次调用", disabled:"豆包未启用", ok:"最近调用成功", unmetered:"调用成功，未返回用量"
};
const number = (n:number)=>n.toLocaleString("zh-CN");
const time = (s:string)=>new Date(s).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai",hour12:false});
function charge(d:Day){
  if(d.low===null || d.high===null || (!d.tokens && (d.failed || d.held)))return "暂无法估算";
  if(d.low===d.high)return "¥"+d.low.toFixed(6);
  return "¥"+d.low.toFixed(4)+" – "+d.high.toFixed(4);
}

export default function ArkHealth({secret}:{secret:string}){
  const [data,setData]=useState<Report>();
  const [failed,setFailed]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    let timer:ReturnType<typeof setTimeout>;
    async function load(){
      try{
        const r=await fetch("http://127.0.0.1:18080/api/v1/ark-health",{
          cache:"no-store", signal:controller.signal,
          headers:{"X-Internal-API-Key":secret,"X-Tenant-ID":"nap-trial"}
        });
        if(!r.ok)throw Error();
        const value:Report=await r.json();
        if(!controller.signal.aborted){setData(value);setFailed(false)}
      }catch{if(!controller.signal.aborted)setFailed(true)}
      finally{if(!controller.signal.aborted)timer=setTimeout(load,15000)}
    }
    setData(undefined);
    void load();
    return ()=>{controller.abort();clearTimeout(timer)};
  },[secret]);
  if(failed)return <p role="alert" className="rounded-xl bg-amber-50 p-4 text-amber-900">无法读取豆包状态，请检查本机试用服务。页面将自动重试。</p>;
  if(!data)return <p className="p-3 text-sm">正在检查豆包用量…</p>;
  const days=Object.entries(data.days).sort(([a],[b])=>b.localeCompare(a));
  const today=days[0][1];
  const warn=!!data.retry || data.low_budget;
  const queue=data.backlog;
  return <section aria-label="豆包运行状态" className="my-4 rounded-2xl border bg-white p-5 text-sm text-slate-800">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="font-semibold">豆包 · 自动学习</h2>
      <span className="text-xs text-slate-500">{data.success?"最近成功 "+time(data.success):"尚无成功记录"} · 北京时间</span>
    </div>
    <div role={warn?"alert":"status"} className={"my-3 rounded-xl px-4 py-3 "+(warn?"bg-amber-50 text-amber-950":"bg-slate-50")}>
      <strong>{labels[data.status]??"状态未知"}</strong>
      {data.status==="overdue"&&<a className="ml-3 underline" href="https://console.volcengine.com/" target="_blank" rel="noreferrer">前往火山引擎</a>}
      {data.status==="overdue"&&<p>方舟返回 AccountOverdueError。请核对密钥所属账户的余额与账单。本地 Token 预算仅限制用量，不能抵扣平台费用。</p>}
      {data.retry&&<p>最早重试时间 {time(data.retry)}，受每日预算限制。恢复后自动补分析，QQ 采集独立运行。</p>}
      {data.low_budget&&<p>今日剩余额度不足以发起常规请求，次日 00:00 自动重置。</p>}
    </div>
    <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
      {[
        ["待补分析",number(queue.messages)+" 条 · "+number(queue.topics)+" 个待归并问题"],
        ["今日记录 Token",number(today.tokens)],
        ["今日估算费用",charge(today)],
        ["预算占用（含预留）",number(data.used)+" / "+number(data.budget)]
      ].map(([label,value])=><div key={label}><dt className="text-xs text-slate-500">{label}</dt><dd className="mt-1 font-semibold tabular-nums">{value}</dd></div>)}
    </dl>
    {queue.expires&&<p className="mt-3 text-xs text-amber-800">最早一条待分析消息将在 {time(queue.expires)} 到期，过期后无法从本地补分析。</p>}
    <details className="mt-4 border-t pt-3">
      <summary className="cursor-pointer font-medium text-teal-800">近 7 天用量与费用</summary>
      <div className="overflow-x-auto"><table className="my-3 w-full whitespace-nowrap text-right text-xs tabular-nums">
        <thead><tr>{["日期","成功 / 失败","记录 Token","未核实预留","估算费用"].map(h=><th className="p-2" key={h}>{h}</th>)}</tr></thead>
        <tbody>{days.map(([date,d])=><tr className="border-t" key={date}>
          <td className="p-2">{date}</td><td>{d.ok} / {d.failed}</td><td>{number(d.tokens)}</td><td>{number(d.held)}</td><td>{charge(d)}</td>
        </tr>)}</tbody>
      </table></div>
      <p className="text-xs leading-5 text-slate-500">按配置单价或方舟常规在线文本价估算。旧记录缺少输入输出明细时仅显示参考范围，未核实预留不计费估算。实际金额以火山引擎账单为准。积压按消息去重，不含最近 90 秒。</p>
    </details>
  </section>
}
