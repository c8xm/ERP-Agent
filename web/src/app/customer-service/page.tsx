"use client";

import { useEffect, useState } from "react";
import GroupReport from "./GroupReport";
import ProductGaps from "./ProductGaps";
import TrialHealth from "./TrialHealth";
import ArkHealth from "./ArkHealth";
import ReplyPreview from "./ReplyPreview";
import { Headphones, RefreshCw, Clipboard, ShieldCheck, ArrowLeft, Inbox } from "lucide-react";

type Row = { id:string; question:string; answer:string; status:string; score?:number; draft_source?:string; case_summary?:string;
  audit?:{group:string;reason:string;links:string[]};
  reply_policy?:string;
  needs_human?:boolean; human_reason?:string; qq_number?:string; qq_label?:string; created_at?:string;
  confidence?:number; conversation?:string; adapter?:string; evidence?:string[]; sources?:string[];note?:string;updated_at?:string };
type Stats = { mode:string; total:number; auto:number; handoff:number; corrected:number; trial_doubao?:boolean;
  friend_test?:{state:string;peer:string;until:number;context?:boolean;variants?:boolean;receipt?:string|null;results?:Record<string,string>}|null;
  documents:number; unanswered:[string,number][]; tokens:number; cost:number|null };
type Version = {id:string; version:number; item:string; reviewer:string; created_at:string};
type Watch = {state:string; view:string|null; bound:boolean; result:string|null;
  study_view:string|null;study_kind:string|null;learning:boolean;pages:number;created:number};
const watcherStates:Record<string,string>={
  offline:"监听器离线",no_qq:"等待你启动 QQ",no_account:"等待已配置的 QQ 账号和可见主窗口",
  no_private:"请打开客户私聊，滚到消息底部并保持窗口可见",unavailable:"控件变化或连接中断，已暂停",
  ready:"已识别私聊，等待你核对身份",unsupported:"遇到无法识别的消息，请手动查看 QQ"
};
const names:Record<string,string>={draft:"待确认", handoff:"需人工", replied:"已回复", edited:"已纠正",
  adopted:"已采纳", pending:"待审核", failed:"发送失败", unknown:"回执未知", silenced:"已静默",sending:"发送中"};
const modes:Record<string,string>={draft:"草稿模式",auto:"自动模式",observe:"观察模式"};
const button="rounded-lg px-4 min-h-11 inline-flex items-center justify-center gap-2 text-sm font-medium transition hover:-translate-y-0.5 active:translate-y-0 motion-reduce:transform-none disabled:opacity-60";
const primary=button+" bg-teal-800 hover:bg-teal-900 text-white";
const plain=button+" bg-white border border-slate-200 hover:border-teal-600";
const field="rounded-lg border border-slate-300 p-3 outline-teal-700 w-full text-sm leading-6";

export default function CustomerService(){
  const [key,setKey]=useState(""), [tenant,setTenant]=useState("default");
  const trial=tenant==="nap-trial";
  useEffect(()=>{if(new URLSearchParams(window.location.search).get("trial")==="1")setTenant("nap-trial")},[]);
  const [stats,setStats]=useState<Stats>(),[drafts,setDrafts]=useState<Row[]>([]);
  const [reviews,setReviews]=useState<Row[]>([]),[versions,setVersions]=useState<Version[]>([]);
  const [reviewQuery,setReviewQuery]=useState(""),[missingOnly,setMissingOnly]=useState(false);
  const [scope,setScope]=useState(""),[checked,setChecked]=useState<Record<string,string>>({});
  const [tab,setTab]=useState(0), [focus,setFocus]=useState<Row>();
  const [q,setQ]=useState(""),[a,setA]=useState(""),[message,setMessage]=useState("");
  const [busy,setBusy]=useState(false);
  const [tasks,setTasks]=useState<Row[]>([]),[onlyHuman,setOnlyHuman]=useState(false);
  const [watch,setWatch]=useState<Watch>(), [owner,setOwner]=useState(""), [peer,setPeer]=useState("");
  const connected=!!stats;
  const [target,setTarget]=useState(""),[aliases,setAliases]=useState("");
  useEffect(()=>{setTarget("");setAliases("")},[watch?.study_view]);
  async function study(stop:boolean){
    setBusy(true);
    try{
      const next=await api("channels/uia/watch/study/"+(stop?"stop":"start"),
        stop?{}:{view:watch?.study_view,self_id:owner,peer:target,aliases});
      setWatch(next);setMessage(stop?"持续学习已停止":"已开始学习当前可见会话");
    }catch{setMessage("未启用，请核对当前会话、本人号码和内部成员的群名片。")}
    finally{setBusy(false)}
  }
  useEffect(()=>{
    if(!connected||busy)return;
    let active=true, polling=false;
    async function poll(){
      if(polling)return;
      polling=true;
      try{
        const [rows,metrics,todo,pending]=await Promise.all([api("drafts"),api("drafts/metrics"),api("drafts?pending_human=true"),api("reviews")]);
        if(!active)return;
        setStats(metrics);setDrafts(rows);setTasks(todo);
        setReviews(pending);
        const queue=onlyHuman?todo:rows;
        if(tab===0&&!focus&&queue.length)choose(queue[0]);
        if(tenant==="default"){
          const status=await api("channels/uia/watch");
          if(active)setWatch(status);
        }
      }catch{if(active)setWatch(undefined)}
      finally{polling=false}
    }
    void poll();
    const timer=setInterval(poll,2500);
    return ()=>{active=false;clearInterval(timer)};
    // Keep the selected draft and unsaved edits intact while new rows arrive.
  },[connected,busy,key,tenant,tab,focus?.id,onlyHuman]);
  useEffect(()=>{setPeer("")},[watch?.view]);
  async function bindChat(stop=false){
    setBusy(true);setMessage("");
    try{
      const state=await api("channels/uia/watch/"+(stop?"stop":"bind"),stop?{}:{
        view:watch?.view,self_id:owner.trim(),peer:peer.trim()
      });
      setWatch(state);setPeer("");
      setMessage(stop?"已停止接收新消息":"已绑定，仅处理之后的新消息");
    }catch{setMessage("绑定操作失败，请核对号码、排除名单、窗口和草稿模式，再重试。")}
    finally{setBusy(false)}
  }
  const fold=(s:string)=>s.normalize("NFKC").toLowerCase().replace(/[\s?!。-]/g,"");
  const visible=(items:Row[])=>items.filter(r=>(!scope||scope===r.audit?.group)&&(!missingOnly||!r.answer.trim())&&
    (!reviewQuery.trim()||[r.question,r.answer,r.note,...(r.sources||[])].some(x=>fold(x||"").includes(fold(reviewQuery)))));
  const list=tab===0?(onlyHuman?tasks:drafts):visible(reviews);
  const selected=list.filter(r=>r.updated_at&&checked[r.id]===r.updated_at);
  const canBatch=scope==="KTPocket 官网"||scope==="Android 通用";
  function approveBatch(){
    if(!canBatch||!selected.length||busy)return;
    if(focus&&(a!==focus.answer||q!==focus.question)){setMessage("请先保存当前修改，再批量审核。");return}
    if(!confirm("批准入库「"+scope+"」中勾选的 "+selected.length+" 条知识？这些答案将用于检索。此操作不会发送 QQ 消息。"))return;
    void refresh("reviews/batch",{group:scope,revisions:Object.fromEntries(selected.map(r=>[r.id,r.updated_at]))});
    setChecked({});
  }
  const conflicts=tab===1&&focus?reviews.filter(r=>r.id!==focus.id&&fold(r.question)===fold(focus.question)&&r.answer!==focus.answer):[];
  function choose(row?:Row){
    setFocus(row);setQ(row?.question||"");setA(row?.answer||"");
  }
  async function api(path:string,body?:object){
    const response=await fetch("http://127.0.0.1:"+(trial?"18080":"8000")+"/api/v1/"+path,{
      headers:{"X-Internal-API-Key":key,"X-Tenant-ID":tenant,"Content-Type":"application/json"},
      cache:"no-store",method:body?"POST":"GET",body:body?JSON.stringify(body):undefined
    });
    if(response.status===409)throw new Error("候选已经变化或存在同题冲突，请刷新后重新核对。");
    if(!response.ok) throw new Error(response.status===401?"管理密钥无效":
      response.status===422?"请检查内容是否可复用并移除动态信息":"操作失败，请刷新后重试");
    return response.json();
  }
  async function refresh(path?:string,body?:object){
    setBusy(true);setMessage("");
    try{
      if(path) await api(path,body||{});
      const [d,r,s,v,t]=await Promise.all(["drafts","reviews","drafts/metrics","reviews/versions","drafts?pending_human=true"].map(p=>api(p)));
      setDrafts(d);setReviews(r);setStats(s);setVersions(v);setTasks(t);
      choose((tab===0?(onlyHuman?t:d):visible(r))[0]);setMessage(path?"已保存":"已同步");
    }catch(error){setMessage(error instanceof Error?error.message:"无法连接本机服务")}
    finally{setBusy(false)}
  }
  function reset(){setTasks([]);setOnlyHuman(false);setWatch(undefined);setOwner("");setPeer("");setStats(undefined);setDrafts([]);setReviews([]);setVersions([]);choose();setMessage("")}
  function review(action:string){void refresh("reviews/"+focus?.id,{question:q,answer:a,action,revision:focus?.sources?.includes("故障案例")?focus.updated_at:undefined})}
  async function learnPage(kind:"private"|"group"){
    const channel=kind==="group"?"客户群":"客户私聊";
    if(!window.confirm("请确认 QQ 当前显示的是目标"+channel+"，本页没有内部账号或系统号发言。仅在本机提取可见问答，进入待审核。"))return;
    setBusy(true);setMessage("正在读取当前 QQ 页…");
    try{
      const r=await api("learning/desktop",{kind,confirmed:true});
      const items=await api("reviews");
      setReviews(items);if(!focus)choose(items[0]);
      setMessage(`当前页 ${r.rows} 行，可用文字 ${r.usable} 条，配对 ${r.paired} 组，新增待审核 ${r.created} 条。`);
    }catch{setMessage("读取未完成。请确认已登录指定 QQ 账号，打开对应的群聊或私聊，保持窗口可见且不切换。")}
    finally{setBusy(false)}
  }
  async function history(){
    setBusy(true);
    try{
      const r=await api("learning/history",{self_id:owner.trim()});
      const items=await api("reviews");
      setReviews(items);if(!focus)choose(items[0]);
      setMessage(`已导入 ${r.files} 个文件，共 ${r.rows} 条，符合范围 ${r.eligible} 条，新增 ${r.candidates} 个待审核问答。跳过 ${r.invalid} 个格式或身份不完整的文件。`);
    }catch{setMessage("导入未完成，请检查本人号码、文件格式与排除名单。")}
    finally{setBusy(false)}
  }
  return <main className="mx-auto max-w-7xl px-4 md:px-8 pb-12">
    <header className="flex flex-wrap items-center justify-between gap-4 py-6 border-b border-slate-200">
      <div className="flex items-center gap-3"><span className="bg-teal-800 p-3 rounded-xl text-white"><Headphones/></span>
        <div><h1 className="font-semibold text-xl">KTR 客服工作台{trial?" · 小号试跑":""}</h1>
          <div className="text-sm text-teal-800">{stats?modes[stats.mode]:"等待连接"}</div></div></div>
      <a href="/" className={plain}><ArrowLeft size={16}/>运营中枢</a>
    </header>
    <form onSubmit={e=>{e.preventDefault();void refresh()}} className="flex flex-wrap items-end gap-3 py-5">
      {trial&&<p className="w-full text-sm text-teal-800">群聊只学习，普通私聊只生成草稿。群友回答需审核后才能使用。</p>}
      {trial&&stats?.friend_test&&<p role="status" className="w-full rounded-xl bg-amber-50 p-3 text-sm text-amber-950">
        好友尾号 {stats.friend_test.peer} · {{
          smart:(stats.friend_test.context?"连续追问测试中，5 分钟内可直接追问，转人工即停止，截止 ":stats.friend_test.variants?"语义测试中，最多三次知识回答和一次转人工，截止 ":"客服测试中，知识回答和转人工各限一次，截止 ")+new Date(stats.friend_test.until*1000).toLocaleTimeString("zh-CN"),
          ended:"本轮客服测试已结束",
          armed:"仅匹配测试口令后回复一次，截止 "+new Date(stats.friend_test.until*1000).toLocaleTimeString("zh-CN"),
          claimed:"已锁定本次测试，等待回执，不会重复发送",
          acknowledged:"发送接口已确认"+(stats.friend_test.receipt?" · 消息编号 "+stats.friend_test.receipt:"")+"，不代表对方已读",
          lock_failed:"防重复标记写入失败，未发起发送",
          duplicate:"已拦截重复请求，未再次发送",
          preflight_failed:"发送前检查失败，未发起发送",
          account:"登录账号不符，未发送",
          scope:"测试范围不符，未发送",
          not_friend:"未确认好友关系，未发送",
          rejected:"接口拒绝发送，不会重试",
          unknown:"未确认发送结果，已停止重试",
          expired:"测试时间已结束"
        }[stats.friend_test.state]}
        {stats.friend_test.results&&Object.entries(stats.friend_test.results).map(([kind,value])=>
          <span className="block" key={kind}>{kind.startsWith("answer")?"知识回答 "+kind.slice(6):"转人工"} · {/^-?\d+$/.test(value)?"发送回执 "+value:value==="sending"?"等待回执":"未确认送达，请人工核查，勿重发"}</span>)}
      </p>}
      {trial&&tasks.length>0&&<button type="button" role="alert" className="w-full rounded-xl border border-orange-300 bg-orange-50 p-3 text-left font-medium text-orange-950"
        onClick={()=>{setTab(0);setOnlyHuman(true);choose(tasks[0])}}>
        待人工回复 {tasks.length} 条 · {tasks[0].qq_label||"客户"} {tasks[0].qq_number} · {tasks[0].human_reason} · 查看待办
      </button>}
      <label className="text-sm w-full sm:w-40">租户<input className={field} required value={tenant}
        onChange={e=>{reset();setTenant(e.target.value)}}/></label>
      <label className="text-sm w-full sm:w-72">管理密钥<input className={field} type="password" required autoComplete="off"
        value={key} onChange={e=>{reset();setKey(e.target.value)}}/></label>
      <button disabled={busy} className={primary}><RefreshCw size={16}/>{busy?"同步中":stats?"刷新队列":"连接本机服务"}</button>
      {stats&&<button type="button" className={plain} onClick={()=>{reset();setKey("")}}>退出工作台</button>}
      <span role="status" className="text-sm py-3 text-slate-600">{message}</span>
    </form>
    {stats&&tenant==="default"&&<section className="mb-5 rounded-xl border bg-white p-5 space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="font-semibold">QQ 私聊 · 只读监听</h2>
        <span role="status" className="text-sm text-teal-800">{!watch?"正在检查连接…":
          watch.bound&&watch.state==="ready"?"已绑定，等待新消息":watcherStates[watch.state]}</span>
        {watch?.bound&&<button className={plain} disabled={busy} onClick={()=>bindChat(true)}>停止监听当前会话</button>}
      </div>
      {watch?.bound?<p className="text-sm text-slate-600">
        仅生成草稿，请核对后自行发送。切换会话会解除绑定，退出工作台不会停止后台监听。
        {watch.result&&" 最近处理结果 · "+(watch.result==="human_takeover_activated"?"人工接管，静默 30 分钟":names[watch.result]||watch.result)}
      </p>:watch?.view&&<form className="flex flex-wrap items-end gap-3" onSubmit={e=>{e.preventDefault();void bindChat()}}>
        <label className="text-sm">本人 QQ 号<input required autoComplete="off" inputMode="numeric" pattern="[1-9][0-9]{4,11}" className={field} value={owner} onChange={e=>setOwner(e.target.value)}/></label>
        <label className="text-sm">当前客户 QQ 号<input required autoComplete="off" inputMode="numeric" pattern="[1-9][0-9]{4,11}" className={field} value={peer} onChange={e=>setPeer(e.target.value)}/></label>
        <button className={primary} disabled={busy||!peer||!owner}>确认并绑定当前私聊</button>
        <p className="text-sm text-slate-600 w-full">请核对当前窗口、本人和客户号码。QQ 不提供号码验证，请勿绑定群聊、内部账号或系统号。只处理绑定后新出现的文字。</p>
      </form>}
    </section>}
    {stats&&tenant==="default"&&<section className="mb-4 rounded-xl border bg-white p-5 space-y-3">
      <h2 className="font-semibold">QQ 持续学习 · {watch?.learning?"学习中":watch?.study_view?"等待核对":"等待可见聊天"}</h2>
      <p className="text-sm text-slate-600">当前会话每次出现新消息或你翻页后自动提取，只进待审核。切换会话后停止。已检查 {watch?.pages||0} 页，新增 {watch?.created||0} 条。</p>
      {watch?.learning?<button disabled={busy} className={plain} onClick={()=>study(true)}>停止持续学习</button>:watch?.study_view&&
      <form className="flex flex-wrap items-end gap-3" onSubmit={e=>{e.preventDefault();void study(false)}}>
        <label className="text-sm">本人 QQ 号<input required className={field} value={owner} pattern="[1-9][0-9]{4,11}" onChange={e=>setOwner(e.target.value)}/></label>
        <label className="text-sm">{watch.study_kind==="group"?"当前群号":"当前客户 QQ 号"}<input required className={field} value={target} pattern="[1-9][0-9]{4,11}" onChange={e=>setTarget(e.target.value)}/></label>
        {watch.study_kind==="group"&&<label className="text-sm">排除内部成员群名片（逗号分隔）<input required className={field} value={aliases} onChange={e=>setAliases(e.target.value)}/></label>}
        <button disabled={busy} className={primary}>确认当前会话并持续学习</button>
        <p className="text-sm text-slate-600 w-full">请核实号码及群名片，QQNT 无法自动验证。仅选择客户会话。持续学习和私聊草稿可分别停止。</p>
      </form>}
    </section>}
    {stats&&<section aria-label="近七日咨询指标" className="grid grid-cols-2 md:grid-cols-5 gap-5 bg-slate-900 text-white rounded-xl p-6">
      {[["近 7 日咨询",stats.total],["自动回复率",stats.auto],["转人工率",stats.handoff],["被纠正率",stats.corrected],["有效知识",stats.documents]].map(([title,value],i)=>
        <div key={title}><div className="text-sm text-slate-300">{title}</div><strong className="text-2xl font-medium">{i>0&&i<4?(Number(value)*100).toFixed(1)+"%":value}</strong></div>)}
    </section>}
    {trial&&stats&&<TrialHealth secret={key}/>}
    {trial&&stats&&<ArkHealth secret={key}/>}
    {trial&&stats&&<ReplyPreview key={key} secret={key} documents={stats.documents}/>}
    {trial&&stats&&<ProductGaps secret={key} onReview={async id=>{
      try{
        const pending:Row[]=await api("reviews");
        setReviews(pending);setOnlyHuman(false);setTab(1);choose(pending.find(row=>row.id===id));
      }catch{setMessage("无法刷新审核队列，请重新同步")}
    }}/>}
    {trial&&stats&&<GroupReport secret={key} onReview={()=>{setOnlyHuman(false);setTab(1);choose(reviews[0])}}/>}
    <nav className="flex flex-wrap gap-2 my-4" aria-label="客服队列">
      <button aria-pressed={onlyHuman} className={onlyHuman?primary:plain}
        onClick={()=>{setTab(0);setOnlyHuman(true);choose(tasks[0])}}>人工待办 {tasks.length}{tasks.length===200?"+":""}</button>
      {["会话 "+drafts.length,"知识审核 "+reviews.length,"未命中 Top 20","知识版本"].map((label,i)=>
      <button key={i} aria-pressed={!onlyHuman&&i===tab} className={!onlyHuman&&tab===i?primary:plain}
        onClick={()=>{setOnlyHuman(false);setTab(i);choose((i===0?drafts:visible(reviews))[0])}}>{label}</button>)}</nav>
    {stats&&tab===1&&tenant==="default"&&<section className="mb-4 rounded-xl border border-teal-200 bg-teal-50 p-5">
      <h2 className="font-semibold">直接学习当前 QQ 页</h2>
      <p className="my-3 text-sm text-slate-700">在 QQ 打开一段完整问答。只读当前页，不切换聊天、不回复。换页后可以再次提取。</p>
      <div className="flex gap-3 flex-wrap">
        <button className={primary} disabled={busy} onClick={()=>learnPage("group")}>学习当前群聊</button>
        <button className={plain} disabled={busy} onClick={()=>learnPage("private")}>学习当前私聊</button>
      </div>
    </section>}
    {stats&&tab===1&&tenant==="default"&&<form className="mb-4 rounded-xl border bg-white p-5 flex flex-wrap items-end gap-3"
      onSubmit={e=>{e.preventDefault();void history()}}>
      <label className="text-sm">导出账号的本人 QQ 号<input className={field} required pattern="[1-9][0-9]{4,11}" autoComplete="off" value={owner} onChange={e=>setOwner(e.target.value)}/></label>
      <button className={primary} disabled={busy}>从本机导入历史问答</button>
      <p className="text-sm w-full text-slate-600">仅扫描 data/history 下的 TXT、CSV、JSON 和 JSONL。文件名示例为 私聊_客户QQ号.txt 或 群聊_群号.txt。只提取候选，不会回复旧消息。</p>
    </form>}
    {!stats?<div className="text-center bg-white border rounded-xl py-24 px-5"><ShieldCheck className="mx-auto text-teal-700 mb-4" size={38}/>
      <h2 className="font-semibold text-lg">连接后查看客户咨询与待审核知识</h2>
      <p className="text-slate-600 mt-2 text-sm">使用本机 .env 中的 INTERNAL_API_KEY，密钥只在本页内存中使用。</p></div>:
    tab<2?<section className="grid md:grid-cols-[320px_1fr] bg-white rounded-xl border overflow-hidden min-h-96">
      <aside className="md:border-r max-h-72 md:max-h-[65vh] overflow-auto">
        {tab===1&&<div className="sticky top-0 bg-white p-3 space-y-2 border-b">
          <select aria-label="依据分类" className={field} value={scope} onChange={e=>{setScope(e.target.value);setChecked({})}}>
            <option value="">全部待审</option>
            {["KTPocket 官网","Android 通用","单独核实","其他待审"].map(s=><option key={s} value={s}>{s} · {reviews.filter(r=>r.audit?.group===s).length}</option>)}
          </select>
          {canBatch&&<div className="flex items-center gap-2 text-sm">
            <button className={plain} onClick={()=>setChecked(list.length===selected.length?{}:Object.fromEntries(list.map(r=>[r.id,r.updated_at||""])))}>{list.length===selected.length?"清空":"全选结果"}</button>
            <button className={primary} disabled={busy||!selected.length} onClick={approveBatch}>批准选中 {selected.length} 条</button>
          </div>}
          <input className={field} aria-label="搜索待审核知识" placeholder="机型、问法、答案或来源" value={reviewQuery} onChange={e=>setReviewQuery(e.target.value)}/>
          <label className="text-sm"><input type="checkbox" checked={missingOnly} onChange={e=>setMissingOnly(e.target.checked)}/> 只看待补充</label>
          <span className="ml-3 text-sm">{list.length} / {reviews.length} 条</span>
          {focus&&!list.includes(focus)&&!list.some(r=>r.id===focus.id)&&<p className="text-xs text-amber-800">当前编辑项不在结果中，请点选左侧问题。</p>}
        </div>}
        {tab===1&&!trial&&<button disabled={busy} className={plain+" m-3"} onClick={()=>refresh("learning/run")}>提取候选问答</button>}
        {list.map(row=><div key={row.id} className="flex items-center">
          {tab===1&&canBatch&&<input type="checkbox" className="ml-3" aria-label={"勾选 "+row.question} checked={!!row.updated_at&&checked[row.id]===row.updated_at} onChange={e=>setChecked({...checked,[row.id]:e.target.checked?row.updated_at||"":""})}/>}
          <button onClick={()=>choose(row)} className={"block min-w-0 w-full text-left p-4 border-b hover:bg-slate-50 "+(focus?.id===row.id?"bg-teal-50 border-l-4 border-l-teal-700":"")}>
          <span className="text-xs text-teal-800">{names[row.status]||row.status} · {row.adapter||row.sources?.find(s=>s.startsWith("历史")||s==="群友回答"||s==="故障案例")||"人工证据"}</span>
          {row.needs_human&&<span className="block truncate mt-1 text-sm text-amber-900">{row.qq_label||"待核实名称"} · {row.qq_number||"号码未提供"}</span>}
          <span className="block truncate mt-1 text-sm font-medium">{row.question}</span></button></div>)}</aside>
      {focus?<div className="p-5 md:p-7 space-y-4 min-w-0">
        {tab===1&&focus.audit&&<div className="rounded-xl bg-slate-50 p-4 text-sm"><strong>{focus.audit.group}</strong>
          <p>{focus.audit.reason}</p>
          {focus.audit.links.map((url,i)=><a key={url} className="mr-4 underline text-teal-800" href={url} target="_blank" rel="noreferrer">官方资料 {i+1}</a>)}
        </div>}
        {tab===1&&focus.note&&!focus.sources?.includes("故障案例")&&<p className="text-sm text-teal-800">{focus.note}</p>}
        {tab===1&&focus.sources?.filter(s=>s.startsWith("同义问法")).map(s=><p className="text-sm" key={s}>{s}</p>)}
        {conflicts.length>0&&<section className="rounded-xl bg-amber-50 text-amber-950 p-4">
          <strong>同题有不同答复，请核对适用版本再批准</strong>
          {conflicts.map(r=><p className="mt-2" key={r.id}>{r.answer||"待补充"}</p>)}
        </section>}
        {trial&&tab===1&&focus.sources?.includes("故障案例")&&<section className="rounded-xl p-4 bg-teal-50 text-teal-950 break-words">
          <strong>故障案例 · {focus.answer?"方案待审核":"待补充有效方案"}{focus.sources.includes("测试会话")?" · 测试会话":""}</strong>
          <p className="mt-2">{focus.note}</p>
          <p className="text-xs mt-2">排查记录仅供审核。请核实机型与适用条件，只将可复用的解决方案写入知识答案。</p>
        </section>}
        {trial&&focus.case_summary&&<div className="rounded-xl p-4 bg-teal-50 text-teal-950 break-words">
          <strong>客户自述 · 待核实</strong><p>{focus.case_summary}</p>
          <p className="text-xs mt-1">已尝试的步骤仅供跟进，不能作为解决方案入库。</p>
        </div>}
        {focus.needs_human&&<div className="rounded-xl p-4 bg-amber-50 text-amber-950 break-words">
          <strong>{focus.human_reason} · {focus.qq_label||"昵称未提供"}</strong>
          <p className="text-sm my-2">QQ 号 {focus.qq_number||"渠道未提供"} · {focus.adapter==="qq_uia"?"按人工绑定号码跟进":"按消息来源跟进"}</p>
          <button className={plain} disabled={busy} onClick={()=>refresh("drafts/"+focus.id+"/resolve")}>标记已处理</button>
        </div>}
        <div className="text-sm text-slate-600 break-all">{focus.conversation||"待审核问答"} · {tab?"配对":"检索"}分数 {Number(focus.score??focus.confidence).toFixed(2)}</div>
        <label className="block text-sm">客户问题<textarea readOnly={!tab} className={field} value={q} onChange={e=>setQ(e.target.value)}/></label>
        <label className="block text-sm">{tab?"知识答案":"最终回复"}<textarea className={field} rows={6} value={a} onChange={e=>setA(e.target.value)}/></label>
        <div className="flex flex-wrap gap-2">{tab?<><button className={primary} disabled={busy||!a.trim()} onClick={()=>review("approve")}>批准入库</button>
          <button className={plain} disabled={busy} onClick={()=>review("edit")}>保存修改</button>
          <button className={plain} disabled={busy} onClick={()=>review("reject")}>驳回</button></>:
          <><button className={primary} disabled={!a} onClick={()=>navigator.clipboard.writeText(a).then(()=>setMessage("已复制，请在 QQ 核对后发送"),()=>setMessage("复制失败，请手动复制"))}><Clipboard size={16}/>复制回复</button>
          <button className={plain} disabled={busy||!a.trim()} onClick={()=>refresh("drafts/"+focus.id+"/feedback",{text:a})}>记录已人工发送的回复</button></>}</div>
        {trial&&<p className="text-sm text-teal-800">{tab===1?(focus.sources?.includes("故障案例")?focus.sources.filter(s=>s.length<24).join(" · "):focus.sources?.includes("人工补充")?"人工补充 · 待审核":focus.sources?.includes("豆包整理")?"豆包整理 · 待人工审核":"本地配对 · 待人工审核"):(focus.draft_source||"本地草稿或人工修订")}</p>}
        {trial&&focus.reply_policy&&<p className="text-sm text-slate-600">自动回复预演 · {focus.reply_policy}</p>}
        <details className="text-sm text-slate-600 break-all"><summary>来源编号</summary>{(focus.sources||focus.evidence||[]).join(" / ")||"暂无引用"}</details>
      </div>:<div className="m-auto p-10 text-slate-500 text-center"><Inbox className="mx-auto mb-2"/>当前队列为空</div>}
    </section>:tab===2?<section><h2>近 7 日未命中问题</h2>
      <p className="text-sm text-slate-600 py-3">模型用量 {stats.tokens} tokens · 估算费用 {stats.cost?.toFixed(4)??"未配置单价"}</p>
      {stats.unanswered.length===0&&"暂无未命中问题"}
      {stats.unanswered.map(([text,n])=><div key={text} className="flex justify-between p-4 border-b gap-5"><span className="break-all">{text}</span><b>{n}</b></div>)}</section>:
      <section>{!versions.length&&"尚无已发布版本"}{versions.map(v=><div key={v.id} className="flex flex-wrap items-center gap-3 border-b py-3">
        <span>{v.item.slice(0,10)} · 第 {v.version} 版 · {new Date(v.created_at).toLocaleString()}</span>
        <button disabled={busy} className={plain} onClick={()=>{if(confirm("将此版本恢复为当前知识？"))void refresh("reviews/versions/"+v.id+"/restore")}}>恢复此版本</button></div>)}</section>}
  </main>
}
