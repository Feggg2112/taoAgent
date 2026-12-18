const isAgent=location.pathname==='/agents.html'
const resource=isAgent?'agents':'models'
const dialog=document.querySelector('dialog')
const editor=$('editor')
let editing='',providers=[]
$('intro').textContent=isAgent?'为不同业务场景设置字段别名、查询规则和模型。':'配置 OpenAI 兼容服务。默认模型用于没有单独绑定模型的智能体。'
$('test').hidden=isAgent
function edit(item={}){
  editing=item.id||''
  $('caption').textContent=(editing?'编辑':'新建')+(isAgent?'智能体':'模型')
  $('feedback').textContent=''
  $('inputs').replaceChildren()
  function field(key,title,type='text',hint='',fallback=''){
    const label=el('label',title)
    const input=el(['select','textarea'].includes(type)?type:'input')
    if(input.tagName==='INPUT')input.type=type
    input.name=key
    if(type==='select'){
      input.add(new Option('跟随默认模型（未设置时使用离线演示）',''))
      input.add(new Option('始终离线演示','offline'))
      for(const m of providers)input.add(new Option(m.name,m.id))
    }
    if(type==='checkbox')input.checked=!!item[key]
    else input.value=item[key]??fallback
    input.placeholder=hint
    input.required=['name','model','baseUrl','defaultPageSize','timeout'].includes(key)
    label.append(input)
    $('inputs').append(label)
  }
  field('name','名称')
  if(isAgent){
    field('description','描述')
    field('modelId','绑定模型','select')
    field('systemPrompt','系统提示词','textarea')
    field('knowledge','业务知识（每行一条）','textarea')
    field('fieldAliases','字段别名（每行一个 别名=表头）','textarea','客户=客户名称')
    editor.elements.knowledge.value=(item.knowledge||[]).join('\n')
    editor.elements.fieldAliases.value=Object.entries(item.fieldAliases||{}).map(([a,b])=>a+'='+b).join('\n')
    field('defaultPageSize','每页记录数（1–200）','number','',20)
  }else{
    field('baseUrl','Base URL','url','https://api.openai.com/v1')
    field('model','模型 ID')
    const auth=el('select')
    auth.add(new Option('直接保存 API Key','direct'))
    auth.add(new Option('使用 OPENAI_API_KEY 环境变量','OPENAI_API_KEY'))
    auth.add(new Option('使用自定义环境变量','custom'))
    auth.add(new Option('无需认证',''))
    auth.value=item.hasApiKey||!item.id?'direct':item.keyEnv&&item.keyEnv!=='OPENAI_API_KEY'?'custom':item.keyEnv||''
    auth.id='auth'
    const authLabel=el('label','认证方式')
    authLabel.append(auth)
    $('inputs').append(authLabel)
    field('keyEnv','自定义环境变量名','text','例如 AGENT_DEMO_KEY')
    field('apiKey','API Key','password',item.hasApiKey?'已保存，留空沿用原密钥':'请输入 API Key')
    const secret=editor.elements.apiKey
    secret.autocomplete='new-password'
    secret.dataset.saved=item.hasApiKey?'yes':'no'
    const env=editor.elements.keyEnv
    const tip=el('small')
    $('inputs').append(tip)
    let customName=auth.value==='custom'?env.value:''
    env.oninput=()=>{customName=env.value}
    auth.onchange=()=>{
      const custom=auth.value==='custom'
      env.parentElement.hidden=!custom
      const direct=auth.value==='direct'
      secret.parentElement.hidden=!direct
      secret.disabled=!direct
      secret.required=direct&&!item.hasApiKey
      env.value=custom?customName:direct?'':auth.value
      tip.textContent=direct?'密钥将以明文保存在本机项目的 config/models.json 中。':custom?'仅填写变量名，例如 AGENT_DEMO_KEY。请勿粘贴密钥。':auth.value?'请在启动服务前将密钥设置为 OPENAI_API_KEY 环境变量。':'仅适用于无需 API Key 的服务。'
      $('feedback').textContent=''
    }
    auth.onchange()
    field('timeout','超时秒数（1–180）','number','',45)
    field('isDefault','设为默认模型','checkbox')
  }
  dialog.showModal()
}
function values(){
  const data=Object.fromEntries(new FormData(editor))
  if(isAgent){
    data.knowledge=data.knowledge.split('\n').map(x=>x.trim()).filter(Boolean)
    data.fieldAliases=Object.fromEntries(data.fieldAliases.split('\n').filter(x=>x.trim()).map(row=>{
      const pair=row.split('=').map(x=>x.trim())
      if(pair.length!==2||pair.some(x=>!x))throw Error('请按 别名=表头 填写')
      return pair
    }))
  }else{
    data.keyEnv=data.keyEnv.trim()
    if($('auth').value==='direct'){
      data.apiKey=data.apiKey.trim()
      if(!data.apiKey&&editor.elements.apiKey.dataset.saved!=='yes')throw Error('请填写 API Key')
      if(/[^!-~]/.test(data.apiKey))throw Error('密钥含空格或无效字符')
    }
    if(!editor.elements.keyEnv.parentElement.hidden&&!/^AGENT_[A-Z0-9_]+_KEY$/.test(data.keyEnv))
      throw Error('请填写环境变量名，例如 AGENT_DEMO_KEY。中间只能用大写字母、数字和下划线。请勿填写密钥本身。')
    data.isDefault=editor.elements.isDefault.checked
  }
  return data
}
$('new').onclick=()=>edit()
$('cancel').onclick=()=>dialog.close()
$('test').onclick=async()=>{
  if(!editor.reportValidity())return
  $('test').disabled=true
  $('feedback').textContent='正在测试…'
  try{
    const data=values()
    const result=await api('models/test'+(editing&&data.apiKey===''?'?savedId='+encodeURIComponent(editing):''),'POST',data)
    $('feedback').textContent='连接成功，JSON 验证通过 · '+result.ms+' ms'
  }catch(e){$('feedback').textContent=e.message}
  finally{$('test').disabled=false}
}
editor.onsubmit=async e=>{
  e.preventDefault()
  try{
    const data=values()
    const keep=editing&&data.apiKey===''?'?keepKey=true':''
    await api(resource+(editing?'/'+editing:'')+keep,editing?'PUT':'POST',data)
    dialog.close()
    await refresh()
  }catch(e){$('feedback').textContent=e.message}
}
async function refresh(){
  providers=await api('models')
  const items=isAgent?await api('agents'):providers
  $('list').replaceChildren()
  if(!items.length)$('list').append(el('p',isAgent?'还没有智能体，请新建一个助手。':'尚未配置模型。工作台当前可使用离线示例。','panel'))
  for(const item of items){
    const row=el('div',null,'panel line')
    const info=el('div')
    info.append(el('b',item.name+(item.isDefault?' · 默认':'')),el('p',isAgent?item.description||'未填写描述':item.model+' · '+item.baseUrl))
    const update=el('button','编辑'),del=el('button','删除')
    update.onclick=()=>edit(item)
    del.onclick=async()=>{
      if(!confirm('确定删除「'+item.name+'」？'))return
      try{await api(resource+'/'+item.id,'DELETE');await refresh()}catch(e){alert(e.message)}
    }
    row.append(info,update,del)
    $('list').append(row)
  }
}
refresh().catch(e=>$('intro').textContent=e.message)
