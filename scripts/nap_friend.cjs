// Send only a fixed acknowledgement, a scoped approved answer or a fixed handoff.
const fs = require('node:fs')
const locks='/run/nap-study/friend-locks/'

function claim(name) {
  try {
    fs.writeFileSync(locks+name,'claimed',{flag:'wx',mode:0o600})
  } catch(e) {
    throw Error(e.code==='EEXIST'?'duplicate':'lock_failed')
  }
}

function probe() {
  const name='probe-'+require('node:crypto').randomUUID()
  claim(name)
  fs.unlinkSync(locks+name)
}
const answer = '【客服收发测试】已收到你的测试口令，小号自动回复成功。本次测试结束。'

async function check(action, grant, owner, request, now, document) {
  const {account,peer,code,start,until} = grant
  const smart=grant.mode==='smart'
  const allowed=smart?['verify','answer','handoff']:['verify','ack']
  if(smart && grant.variants===true)allowed.splice(1,1,'answer1','answer2','answer3','invite')
  const context=smart && grant.context===true && grant.variants===true
  if(context && action==='invite')throw Error('scope')
  if (owner!==account || peer===owner || typeof peer!=='string' || !/^[1-9]\d{4,11}$/.test(peer) ||
      !/^[A-Z]{6}$/.test(code) || !Number.isSafeInteger(start) || !Number.isSafeInteger(until) ||
      until-start>1800 || now<start || now>=until || !allowed.includes(action)) throw Error('scope')
  let text=answer
  if(context && grant.memory===true && action.startsWith('answer') && document?.startsWith('case:')){
    const prompts={
      'case:fault':'机型记下了，具体遇到了什么现象？',
      'case:model':'了解了，请问是哪款掌机？',
      'case:steps':'机型和现象都记下了。之前试过哪些排查步骤？没试过也没关系。',
      'case:noted':'已记下机型、现象和排查情况，后续不用重复描述。'
    }
    if(!Object.hasOwn(prompts,document))throw Error('scope')
    text=(action==='answer1'?'您好，我是 KTR 客服助手。':'')+prompts[document]
  }else if(action.startsWith('answer')){
    const follow=context && ['answer2','answer3'].includes(action)
    let choice
    if(follow && /^[0-9a-f-]{36}:[12]$/.test(document)){
      choice=document.slice(-1)
      document=document.slice(0,-2)
    }
    if(!/^[0-9a-f-]{36}$/.test(document) || !Object.hasOwn(grant.answers,document))throw Error('scope')
    text=grant.answers[document]
    if(typeof text!=='string'||!text.startsWith('您好，我是 KTR 客服助手。')||text.length>560)throw Error('scope')
    if(follow)text=text.slice('您好，我是 KTR 客服助手。'.length)
    if(choice){
      if(!text.startsWith('请在当前私聊中说明掌机型号和遇到的问题，客服会进一步核实。'))throw Error('scope')
      text=choice==='1'?'就在当前私聊里说明就可以。':'请告诉我掌机型号和遇到的问题，客服会进一步核实。'
    }
  }
  if(action==='handoff')text='您好，我是 KTR 客服助手。这个问题需要进一步核实，已转交人工客服。请勿发送密码或验证码。'
  if(context && action==='handoff' && document==='follow')text=text.slice('您好，我是 KTR 客服助手。'.length)
  if(action==='invite'){
    const end=new Date((until+8*3600)*1000).toISOString().slice(11,16)
    const questions=['KTR掌机有问题，怎样找真人客服？','我的KTR掌机遇到麻烦了，哪里能联络客服？','请问KTR掌机出问题如何咨询人工服务？','KTR客服几点下班？']
    text='你好，想请你帮忙测试一下 KTR 客服。方便的话，请在北京时间 '+end+' 前把下面四行分别发给我，每次一行，保留测试码和空格，收到回复后再发下一行。最后一条用来测试转人工。谢谢！\n'+questions.map(q=>'测试'+code+' '+q).join('\n')
  }
  if (String((await request('get_login_info',{})).user_id)!==account) throw Error('account')
  const list = await request('get_friend_list',{})
  if (!list.some(f=>!f.bot && !f.is_bot && String(f.user_id)===peer)) throw Error('not_friend')
  if (action==='verify') return 'verified'
  if (Date.now()/1000>=until) throw Error('expired')
  claim(action+'-'+code)
  let res
  try {
    res=await request('send_private_msg',{user_id:Number(peer),message:[{type:'text',data:{text}}]})
  } catch(e) {
    throw Error(/^api_-?\d+$/.test(e.message)?'rejected':'unknown')
  }
  if(!res || !/^-?[1-9]\d*$/.test(String(res.message_id))) throw Error('unknown')
  return 'acknowledged:'+String(res.message_id)
}

async function main() {
  if(process.argv[2]==='probe'){
    probe()
    console.log('writable')
    return
  }
  const cfg=fs.readFileSync('/run/nap-study/napuketto.toml','utf8')
  const owner=cfg.match(/^qq = "(\d+)"/m)[1]
  const token=cfg.match(/^token = "([a-f0-9]{64})"/m)[1]
  const grant=JSON.parse(fs.readFileSync('/friend-test/grant.json','utf8'))
  const action=process.argv[2]
  if(!['verify','ack','answer','handoff','answer1','answer2','answer3','invite'].includes(action))throw Error('scope')
  const suffix=action==='ack'?'':'-'+action
  if(action!=='verify' && (grant.code!==process.argv[3] ||
      !/^[A-Z]{6}$/.test(grant.code) ||
      fs.readFileSync('/friend-test/'+grant.code+suffix+'.result','utf8')!=='claimed')) throw Error('scope')
  async function request(action,params) {
    const res=await fetch('http://127.0.0.1:18376/',{
      method:'POST',redirect:'error',signal:AbortSignal.timeout(6000),
      headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
      body:JSON.stringify({action,params})
    })
    if(!res.ok) throw Error('http_'+res.status)
    const reply=await res.json()
    if(reply.retcode!==0 || reply.status!=='ok') throw Error('api_'+Number(reply.retcode))
    return reply.data
  }
  console.log(await check(action,grant,owner,request,Math.floor(Date.now()/1000),process.argv[4]))
}
module.exports={check}
if(require.main===module) main().catch(e=>{
  console.log(/^(scope|account|not_friend|expired|duplicate|lock_failed|rejected|unknown)$/.test(e.message)?e.message:'preflight_failed')
  process.exitCode=1
})
