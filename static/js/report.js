function initialOrder(){
  const r=spec.report
  return r?[{field:r.orderBy||r.metrics[0].label,direction:r.direction}]:spec.sort
}
function drawReport(summary,total){
  const root=$('reportPanel')
  root.replaceChildren()
  root.hidden=!summary
  if(!summary)return spec.columns
  const r=spec.report
  const metrics=r.metrics.map(m=>({field:m.label,align:'right',thousands:true,decimals:['count','distinct'].includes(m.op)?0:m.decimals}))
  const cards=el('div',null,'metrics')
  metrics.forEach((c,i)=>{
    const card=el('div')
    card.append(el('small',c.field),el('b',formatValue(summary.totals[i],c)))
    cards.append(card)
  })
  root.append(cards)
  if(total&&r.groupBy.length&&r.chart!=='none'){
    const title=el('div',null,'line')
    const picker=el('select')
    picker.ariaLabel='图表指标'
    metrics.forEach((m,i)=>picker.add(new Option(m.field,i)))
    picker.value=r.chartIndex
    title.append(el('small',r.groupBy.join(' / ')+(total>12?' · 当前排序前 12 组':'')),picker)
    const chart=el('div',null,'plot')
    root.append(title,chart)
    function paint(){
      const i=Number(picker.value)
      const points=summary.preview.map(row=>({
        label:row.slice(0,r.groupBy.length).map(v=>v??'空白').join(' / '),
        value:row[r.groupBy.length+i]
      }))
      const values=points.map(p=>p.value??0)
      const low=Math.min(0,...values),high=Math.max(0,...values)
      const y=v=>106-(v-low)/(high-low||1)*74
      const width=Math.max(500,points.length*110)
      const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
      svg.setAttribute('viewBox','0 0 '+width+' 140')
      svg.style.minWidth=width+'px'
      function shape(tag,props,text){
        const node=document.createElementNS(svg.namespaceURI,tag)
        for(const [k,v] of Object.entries(props))node.setAttribute(k,v)
        if(text!=null)node.textContent=text
        svg.append(node)
        return node
      }
      shape('line',{x1:0,x2:width,y1:y(0),y2:y(0),stroke:'var(--line)'})
      let prev
      points.forEach(({label,value},j)=>{
        const x=(j+.5)*width/points.length,top=y(value??0)
        if(value!=null){
          if(r.chart==='line'){
            if(prev)shape('line',{x1:prev.x,y1:prev.top,x2:x,y2:top,stroke:'var(--accent)','stroke-width':2})
            shape('circle',{cx:x,cy:top,r:4,fill:'var(--accent)'})
          }else shape('rect',{x:x-22,y:Math.min(top,y(0)),width:44,height:Math.abs(top-y(0)),rx:4,fill:'var(--accent)'})
        }
        prev=value==null?null:{x,top}
        shape('text',{x,y:top-9},formatValue(value,metrics[i]))
        const t=shape('text',{x,y:129},label.length>8?label.slice(0,7)+'…':label)
        const tip=document.createElementNS(svg.namespaceURI,'title')
        tip.textContent=label
        t.append(tip)
      })
      chart.replaceChildren(svg)
    }
    picker.onchange=paint
    paint()
  }
  return [...r.groupBy.map(field=>({field})),...metrics]
}
