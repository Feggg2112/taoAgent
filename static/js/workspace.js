let worker,agents=[],models=[],undo=[],generation=0,busy=false
const agent=()=>agents.find(a=>a.id===$('agent').value)
function chat(msg,who='assistant'){
  $('chat').append(el('div',msg,who))
  $('chat').scrollTop=$('chat').scrollHeight
}
function controls(){
  $('undo').disabled=busy||!undo.length
  $('restore').disabled=$('confirm').disabled=!spec||busy
  $('suggest').hidden=!spec||!agent()
  $('send').disabled=busy||!spec||!agent()||!$('question').value.trim()
}
function reset(){
  generation++
  seq++
  busy=false
  undo=[]
  $('reportPanel').replaceChildren()
  $('reportPanel').hidden=true
  spec=null
  fields=[]
  conditions=[]
  sort=[]
  document.body.classList.remove('formal')
  $('sidebarScroll').scrollTop=0
  $('question').value=''
  for(const key of ['chat','fields','search','pages','title','summary'])$(key).replaceChildren()
  document.querySelector('thead').replaceChildren()
  document.querySelector('tbody').replaceChildren()
  $('view').hidden=true
  $('empty').hidden=false
  controls()
}
function clearFile(){
  worker?.terminate()
  worker=null
  reset()
  $('sheet').hidden=$('clear').hidden=true
  $('sheet').replaceChildren()
  $('filename').replaceChildren(icon('upload'),'点击上传或拖入表格')
  $('hint').textContent='支持 .xlsx 和 .csv'
  chat(agent()?'你好，上传 Excel 或 CSV 后，告诉我想展示哪些字段，以及需要哪些搜索条件。':'请先在智能体管理中新建助手。')
}
function loadFile(file){
  clearFile()
  if(file&&!/\.(xlsx|csv)$/i.test(file.name))return chat('请选择 .xlsx 或 .csv 文件','error')
  $('clear').hidden=false
  $('filename').replaceChildren(icon('table'),file?.name||'销售订单示例.xlsx')
  $('hint').textContent='正在解析…'
  const w=worker=new Worker('/js/excel-parser.js')
  function fail(msg){
    if(w!==worker)return
    $('hint').textContent='读取失败，请重选文件或工作表'
    chat(msg,'error')
  }
  w.onerror=()=>fail('解析工具启动失败')
  w.onmessage=({data:d})=>{
    if(w!==worker)return
    if(d.kind==='sheets'){
      for(const sheet of d.sheets)$('sheet').add(new Option(sheet,sheet))
      $('sheet').hidden=false
    }else if(d.kind==='error')fail(d.message)
    else if(d.kind==='result')display(d)
    else if(d.sheet===$('sheet').value){
      reset()
      fields=d.fields
      $('hint').textContent=d.count+' 行 · '+fields.length+' 列 · 点击更换'
      for(const f of fields){
        const b=button(f.name,()=>{
          const q=$('question')
          const start=q.selectionStart,end=q.selectionEnd
          const before=q.value.slice(0,start),after=q.value.slice(end)
          const prefix=fields.some(field=>before.endsWith(field.name))?',':''
          const suffix=fields.some(field=>after.startsWith(field.name))?',':''
          const insert=prefix+f.name+suffix
          if(before.length+insert.length+after.length>q.maxLength)return
          q.setRangeText(insert,start,end,'end')
          q.focus({preventScroll:true})
          controls()
        })
        b.title={number:'数值',date:'日期',boolean:'布尔值',string:'文本'}[f.type]
        b.prepend(el('small',{number:'#',date:'日',boolean:'✓',string:'T'}[f.type]))
        $('fields').append(b)
      }
      chat('已读取 '+d.sheet+' 表。点击字段可插入名称，也可以试试下方的示例指令。')
      if(d.missing)chat(d.missing+' 个单元格缺少公式缓存值或存在错误，已按空值显示。请重算后保存。','error')
      render({title:d.sheet+' 表数据查询',sheet:d.sheet,columns:fields.map(f=>({field:f.name})),filters:[],sort:[],searchFields:[],pagination:{pageSize:agent()?.defaultPageSize||20},style:{theme:'light',sticky:true,perRow:3}})
    }
  }
  if(file)file.arrayBuffer().then(buffer=>{if(w===worker)w.postMessage({kind:'open',buffer,csv:/\.csv$/i.test(file.name)},[buffer])}).catch(()=>fail('无法读取文件'))
  else w.postMessage({kind:'open',sample:true})
}
$('sheet').onchange=()=>{
  reset()
  $('hint').textContent='正在读取…'
  worker.postMessage({kind:'sheet',sheet:$('sheet').value})
}
$('file').onchange=e=>{
  if(e.target.files.length)loadFile(e.target.files[0])
  e.target.value=''
}
$('drop').onclick=$('upload').onclick=()=>$('file').click()
$('drop').ondragover=e=>e.preventDefault()
$('drop').ondrop=e=>{e.preventDefault();if(e.dataTransfer.files.length)loadFile(e.dataTransfer.files[0])}
$('sample').onclick=()=>loadFile()
$('clear').onclick=clearFile
$('undo').onclick=()=>render(undo.pop())
$('restore').onclick=()=>{
  undo.push(spec)
  render({...spec,style:{theme:'light',sticky:true,perRow:3},columns:spec.columns.map(({field,label})=>({field,label})),searchFields:spec.searchFields.map(s=>({...s,width:null}))})
}
$('confirm').onclick=()=>document.body.classList.add('formal')
$('back').onclick=()=>document.body.classList.remove('formal')
$('question').oninput=controls
$('question').onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();sendQuestion()}
}
function fill(q){$('question').value=q;$('question').focus();controls()}
$('pick')?.addEventListener('click',()=>{
  const names=fields.map(f=>f.name)
  fill(names.join(',')==='客户名称,订单编号,销售金额,订单状态,创建日期,所属区域'?
    '查询客户名称、销售金额、订单状态、创建日期，客户名称作为模糊搜索项，订单状态作为下拉框，创建日期支持时间范围查询':
    '查询'+names.slice(0,3).join('、')+'，'+names[0]+'作为搜索项')
})
$('reportDemo')?.addEventListener('click',()=>{
  const group=fields.find(f=>f.name==='所属区域')||fields.find(f=>f.enumHint&&f.type==='string')||fields.find(f=>f.type!=='number')
  const metric=fields.find(f=>f.type==='number')
  fill('生成统计报表，'+(group?'按'+group.name+'分组，':'')+(metric?'汇总'+metric.name+'和':'')+'记录数，显示柱状图')
})
$('paint')?.addEventListener('click',()=>fill('改成蓝白商务风格，表头浅蓝色，加上斑马纹'+(spec.columns.some(c=>c.field==='销售金额')?'，销售金额右对齐并保留两位小数':'')+(spec.columns.some(c=>c.field==='订单状态')?'，已完成显示绿色标签，待付款显示橙色标签':'')))
$('send').onclick=sendQuestion
async function sendQuestion(){
  if($('send').disabled)return
  const question=$('question').value.trim()
  const version=generation
  busy=true
  chat(question,'user')
  $('question').value=''
  controls()
  const pending=el('div','正在生成预览…','assistant')
  $('chat').append(pending)
  $('chat').scrollTop=$('chat').scrollHeight
  $('sidebarScroll').scrollTop=$('sidebarScroll').scrollHeight
  try{
    const result=await api('plan','POST',{question,agentId:agent().id,fields,current:spec,sheet:spec.sheet})
    if(version!==generation)return
    if(result.spec){
      undo.push(spec)
      render(result.spec)
    }
    chat(result.clarify||result.message)
  }catch(err){if(version===generation)chat(err.message,'error')}
  finally{pending.remove();if(version===generation){busy=false;controls()}}
}
function mode(){
  const id=agent()?.modelId
  const model=models.find(m=>id?m.id===id:m.isDefault)
  $('mode').textContent=model?model.name:'离线演示'
}
$('agent').onchange=()=>{generation++;busy=false;mode();$('chat').replaceChildren();chat('已切换智能体，当前页面保留。');controls()}
clearFile()
Promise.all([api('agents'),api('models')]).then(([a,m])=>{
  agents=a;models=m
  for(const entry of agents)$('agent').add(new Option(entry.name,entry.id))
  mode()
  if(!worker)clearFile()
  else controls()
}).catch(err=>{
  $('mode').textContent='配置加载失败'
  chat(err.message,'error')
})
window.addEventListener('pagehide',clearFile)
