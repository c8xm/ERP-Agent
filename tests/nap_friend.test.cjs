const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const {check} = require('../scripts/nap_friend.cjs')

test('memory scope can only send the fixed case prompts',async t=>{
  const now=Math.floor(Date.now()/1000)
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-1,until:now+600,mode:'smart',variants:true,context:true,memory:true}
  const sent=[]
  t.mock.method(fs,'writeFileSync',()=>{})
  async function mock(action,params){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    assert.equal(params.user_id,200002)
    sent.push(params.message[0].data.text)
    return {message_id:sent.length}
  }
  await assert.rejects(check('answer1',grant,grant.account,mock,now,'case:unsafe'))
  await assert.rejects(check('answer1',{...grant,memory:false},grant.account,mock,now,'case:model'))
  for(const [i,kind] of ['fault','steps','noted'].entries())
    await check('answer'+(i+1),grant,grant.account,mock,now,'case:'+kind)
  assert.deepEqual(sent,['您好，我是 KTR 客服助手。机型记下了，具体遇到了什么现象？','机型和现象都记下了。之前试过哪些排查步骤？没试过也没关系。','已记下机型、现象和排查情况，后续不用重复描述。'])
})

test('context replies only select fixed supported text and stop introducing',async t=>{
  const now=Math.floor(Date.now()/1000),key='12345678-1234-1234-1234-123456789012'
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-1,until:now+600,mode:'smart',
    variants:true,context:true,answers:{[key]:'您好，我是 KTR 客服助手。请在当前私聊中说明掌机型号和遇到的问题，客服会进一步核实。'}}
  const sent=[]
  t.mock.method(fs,'writeFileSync',()=>{})
  async function mock(action,params){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    sent.push(params.message[0].data.text)
    return {message_id:sent.length}
  }
  for(const [action,doc] of [['invite',key],['answer1',key+':1'],['answer2',key+':3']])
    await assert.rejects(check(action,grant,grant.account,mock,now,doc))
  for(const [action,doc] of [['answer1',key],['answer2',key+':1'],['answer3',key+':2'],['handoff','follow']])
    await check(action,grant,grant.account,mock,now,doc)
  assert.deepEqual(sent,[grant.answers[key],'就在当前私聊里说明就可以。','请告诉我掌机型号和遇到的问题，客服会进一步核实。','这个问题需要进一步核实，已转交人工客服。请勿发送密码或验证码。'])
})

test('variant scope permits one fixed invitation, three answer slots and one escalation',async t=>{
  const now=Math.floor(Date.now()/1000),key='12345678-1234-1234-1234-123456789012'
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-1,until:now+600,mode:'smart',
    variants:true,answers:{[key]:'您好，我是 KTR 客服助手。测试答案。'}}
  const locks=new Set(),sent=[]
  t.mock.method(fs,'writeFileSync',name=>{
    if(locks.has(name))throw Object.assign(Error(),{code:'EEXIST'})
    locks.add(name)
  })
  async function mock(action,params){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    assert.equal(params.user_id,200002)
    sent.push(params.message[0].data.text)
    return {message_id:sent.length}
  }
  for(const action of ['invite','answer1','answer2','answer3','handoff']){
    await check(action,grant,grant.account,mock,now,key)
    await assert.rejects(check(action,grant,grant.account,mock,now,key),/duplicate/)
  }
  assert.equal(sent.length,5)
  assert.equal(sent[0].split('\n').length,5)
  await assert.rejects(check('answer4',grant,grant.account,mock,now,key))
  await assert.rejects(check('invite',{...grant,variants:false},grant.account,mock,now,key))
})

test('smart replies use only previously scoped answers or human receipt',async t=>{
  const now=Math.floor(Date.now()/1000),key='12345678-1234-1234-1234-123456789012'
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-1,until:now+60,mode:'smart',
    answers:{[key]:'您好，我是 KTR 客服助手。测试答案。'}}
  const sent=[]
  t.mock.method(fs,'writeFileSync',()=>{})
  async function mock(action,params){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    assert.equal(action,'send_private_msg')
    assert.equal(params.user_id,200002)
    sent.push(params.message[0].data.text)
    return {message_id:sent.length}
  }
  await assert.rejects(check('ack',grant,grant.account,mock,now))
  await assert.rejects(check('answer',grant,grant.account,mock,now,'arbitrary'))
  await check('answer',grant,grant.account,mock,now,key)
  await check('handoff',grant,grant.account,mock,now)
  assert.equal(sent.length,2)
  assert.equal(sent[0],grant.answers[key])
  assert.match(sent[1],/转交人工/)
})

test('only one fixed acknowledgement to the verified friend', async t=>{
  const now=Math.floor(Date.now()/1000)
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-2,until:now+60}
  let attempts=0, locked=false
  t.mock.method(fs,'writeFileSync',(file,value,opts)=>{
    assert.equal(opts.flag,'wx')
    if(locked)throw Error('claimed')
    locked=true
  })
  async function mock(action,params){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    assert.equal(action,'send_private_msg')
    assert.equal(params.user_id,200002)
    assert.equal(params.message.length,1)
    assert.equal(params.message[0].type,'text')
    assert.match(params.message[0].data.text,/客服收发测试/)
    attempts++
    return {message_id:1212}
  }
  await assert.rejects(check('ack',grant,'300003',mock,now))
  await assert.rejects(check('ack',{...grant,peer:'400004'},grant.account,mock,now))
  await assert.rejects(check('ack',grant,grant.account,mock,now+100))
  await assert.rejects(check('send_group_msg',grant,grant.account,mock,now))
  assert.equal(await check('verify',grant,grant.account,mock,now),'verified')
  assert.equal(attempts,0)
  assert.equal(await check('ack',grant,grant.account,mock,now),'acknowledged:1212')
  await assert.rejects(check('ack',grant,grant.account,mock,now))
  assert.equal(attempts,1)
})

test('permission failure occurs before sending, missing receipt never means success',async t=>{
  const now=Math.floor(Date.now()/1000)
  const grant={account:'100001',peer:'200002',code:'ABCDEF',start:now-1,until:now+60}
  let blocked=true, sends=0
  t.mock.method(fs,'writeFileSync',file=>{
    assert.match(file,/friend-locks\/ack-ABCDEF$/)
    if(blocked)throw Object.assign(Error(),{code:'EACCES'})
  })
  async function mock(action){
    if(action==='get_login_info')return {user_id:100001}
    if(action==='get_friend_list')return [{user_id:200002}]
    sends++
    return {}
  }
  await assert.rejects(check('ack',grant,grant.account,mock,now),/lock_failed/)
  assert.equal(sends,0)
  blocked=false
  await assert.rejects(check('ack',grant,grant.account,mock,now),/unknown/)
  assert.equal(sends,1)
})
