function passes(v,{op,value:b}){
  if(v==null) return false
  if(typeof v==='number') b=Number(b)
  if(typeof v==='boolean') b=b===true||b==='true'
  switch(op){
    case 'contains':return String(v).toLowerCase().includes(String(b).toLowerCase())
    case 'eq':return v===b
    case 'ne':return v!==b
    case 'gt':return v>b
    case 'gte':return v>=b
    case 'lt':return v<b
    case 'lte':return v<=b
  }
}

function aggregate(report,rows,fields,index){
  const dimensions=report.groupBy.map(n=>index.get(n))
  const measures=report.metrics.map(m=>({...m,i:index.get(m.field)}))
  const groups=new Map()
  function create(){
    return measures.map(m=>({n:0,sum:0,min:Infinity,max:-Infinity,unique:m.op==='distinct'?new Set():null}))
  }
  function update(state,row){
    measures.forEach(({op,i},j)=>{
      const s=state[j],v=row[i]
      if(op==='count'){s.n++;return}
      if(v==null)return
      if(s.unique){s.unique.add(v);return}
      s.n++;s.sum+=v
      s.min=Math.min(s.min,v)
      s.max=Math.max(s.max,v)
    })
  }
  function finish(state){
    return measures.map(({op},i)=>{
      const s=state[i]
      if(op==='count')return s.n
      if(op==='distinct')return s.unique.size
      if(!s.n)return null
      return op==='avg'?s.sum/s.n:s[op]
    })
  }
  const all=create()
  for(const row of rows){
    const keys=dimensions.map(i=>fields[i].type==='date'&&row[i]?row[i].slice(0,{year:4,month:7,day:10}[report.period]):row[i])
    const key=JSON.stringify(keys)
    if(!groups.has(key))groups.set(key,{keys,state:create()})
    update(groups.get(key).state,row)
    update(all,row)
  }
  return {totals:finish(all),data:Array.from(groups.values(),g=>[...g.keys,...finish(g.state)])}
}

function engine(fields,rows){
  const index=new Map(fields.map((f,i)=>[f.name,i]))
  const choices=new Map()
  let cached='',hits,summary
  const compare=new Intl.Collator('zh-CN',{numeric:false}).compare
  return ({filters,sort,page,size,dropdowns,report})=>{
    const key=JSON.stringify([filters,sort,report])
    if(key!==cached){
      const tests=filters.map(f=>({...f,i:index.get(f.field)}))
      hits=rows.filter(row=>tests.every(t=>passes(row[t.i],t)))
      let output=index
      summary=null
      if(report){
        const {totals,data}=aggregate(report,hits,fields,index)
        summary={totals,count:hits.length}
        hits=data
        output=new Map([...report.groupBy,...report.metrics.map(m=>m.label)].map((k,i)=>[k,i]))
      }
      const order=sort.map(s=>[output.get(s.field),s.direction==='desc'?-1:1])
      if(order.length) hits.sort((a,b)=>{
        for(const [i,d] of order){
          const x=a[i],y=b[i]
          if(x===y)continue
          if(x==null||y==null)return x==null?1:-1
          const diff=typeof x==='string'?compare(x,y):x-y
          if(diff)return d*diff
        }
        return 0
      })
      if(summary)summary.preview=hits.slice(0,12)
      cached=key
    }
    const options=dropdowns.map(name=>{
      const i=index.get(name)
      if(!choices.has(i))choices.set(i,[...new Set(rows.map(r=>r[i]).filter(v=>v!=null))])
      return [name,choices.get(i)]
    })
    return {summary,total:hits.length,rows:hits.slice((page-1)*size,page*size),options}
  }
}
