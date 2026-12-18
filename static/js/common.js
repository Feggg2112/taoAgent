const $=id=>document.getElementById(id)
function el(tag,txt,cls){
  const node=document.createElement(tag)
  if(txt!=null)node.textContent=txt
  if(cls)node.className=cls
  return node
}
async function api(path,method='GET',body){
  const r=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
  const data=await r.json()
  if(!r.ok)throw Error(Array.isArray(data.detail)?data.detail.map(e=>e.loc.slice(1).join('.')+' '+e.msg).join(' / '):data.detail||'请求失败')
  return data
}
const paths={
 logo:'M3 7 12 2l9 5-9 5z M3 12l9 5 9-5 M3 17l9 5 9-5',
 grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
 bot:'M12 3v4m-2-4h4 M5 7h14q2 0 2 2v9q0 2-2 2H5q-2 0-2-2V9q0-2 2-2 M8 12v2m8-2v2 M1 12v3m22-3v3',
 box:'M12 2 3 7v10l9 5 9-5V7z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5',
 upload:'M12 16V3m-5 5 5-5 5 5M4 15v4q0 2 2 2h12q2 0 2-2v-4',
 table:'M3 4h18v16H3z M3 9h18 M3 14h18 M10 9v11',
 undo:'M9 5 3 11l6 6 M4 11h10q7 0 7 8',
 reset:'M3 11a9 9 0 1 1 2 7M3 4v7h7',
 spark:'M10 4c1 7 2 8 8 9-6 1-7 2-8 9-1-7-2-8-8-9 6-1 7-2 8-9ZM19 2v6m-3-3h6',
 send:'M12 20V4M5 11l7-7 7 7',
 lock:'M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3',
 check:'M4 12l5 5L20 6'
}
function icon(key){
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
  svg.setAttribute('viewBox','0 0 24 24')
  const path=document.createElementNS(svg.namespaceURI,'path')
  path.setAttribute('d',paths[key])
  svg.append(path)
  return svg
}
const header=document.querySelector('header')
const brand=el('strong','Agent Studio')
brand.prepend(icon('logo'))
header.append(brand)
for(const [url,title,key] of [['/','智能体工作台','grid'],['/agents.html','智能体管理','bot'],['/models.html','模型管理','box']]){
  const a=el('a',title,location.pathname===url?'active':'')
  a.href=url
  a.prepend(icon(key))
  header.append(a)
}
const privacy=el('span','数据在本地处理','privacy')
privacy.prepend(icon('lock'))
header.append(privacy)
document.querySelectorAll('[data-icon]').forEach(e=>e.prepend(icon(e.dataset.icon)))
