(() => {
  // Per-file "Clean subtitles" action: queues the subtitles-only clean-subtitles job
  // (no transcription). The server refuses with a reason when the feature or
  // Subtitle Assist is disabled.
  const base=p=>String(p||'').replace(/\\/g,'/').split('/').pop();

  async function request(path,options={}){
    const r=await fetch(path,{credentials:'same-origin',headers:{'Content-Type':'application/json'},...options});
    let data={};try{data=await r.json()}catch(_){ }
    if(!r.ok)throw new Error(data.detail||data.error||`HTTP ${r.status}`);return data;
  }

  window.cleanSubtitles=async function(path){
    if(!confirm('Clean subtitles for '+base(path)+'?\n\nAdds or replaces the CLEAN subtitle track without re-transcribing. Every other track, including CLEAN audio, is kept as-is.'))return;
    try{
      const result=await request('/api/process',{method:'POST',body:JSON.stringify({path,mode:'clean-subtitles'})});
      if(typeof window.refreshQueueMini==='function')await window.refreshQueueMini();
      if(typeof window.refresh==='function')window.refresh();
      return result;
    }catch(e){
      alert('Could not clean subtitles for '+base(path)+':\n\n'+(e?.message||String(e)));
    }
  };

  const PROCESS_LABELS=new Set(['Process / Reprocess','Process']);
  function pathFrom(button){
    const m=/reprocess\((".*")\)/.exec(button.getAttribute('onclick')||'');
    if(!m)return null;
    try{return JSON.parse(m[1])}catch(_){return null}
  }
  function decorate(root=document){
    root.querySelectorAll('button[onclick*="reprocess("]').forEach(btn=>{
      if(btn.dataset.fsCleanSubs||!PROCESS_LABELS.has(btn.textContent.trim()))return;
      const path=pathFrom(btn);if(!path)return;
      btn.dataset.fsCleanSubs='1';
      const extra=document.createElement('button');
      extra.type='button';extra.className='fs-clean-subs';extra.textContent='Clean subtitles';
      extra.title='Add or replace the CLEAN subtitle track (no transcription)';
      extra.style.marginLeft='6px';
      extra.addEventListener('click',ev=>{ev.preventDefault();ev.stopPropagation();window.cleanSubtitles(path)});
      btn.insertAdjacentElement('afterend',extra);
    });
  }
  // Settings: CLEAN subtitle controls only apply when Subtitle Assist is on.
  const CLEAN_SUB_IDS=['sCleanSubEnabled','sCleanSubMask','sCleanSubTitle','sCleanSubLang','sCleanSubFirst','sCleanSubDefault'];
  window.syncCleanSubtitleAvailability=function(){
    const assist=document.getElementById('sSubEnabled');if(!assist)return;
    const off=assist.value!=='true';
    CLEAN_SUB_IDS.forEach(id=>{const el=document.getElementById(id);if(el)el.disabled=off});
    const hint=document.getElementById('sCleanSubHint');if(hint)hint.hidden=!off;
  };
  document.addEventListener('change',ev=>{if(ev.target&&ev.target.id==='sSubEnabled')window.syncCleanSubtitleAvailability()});

  const start=()=>{decorate();window.syncCleanSubtitleAvailability();new MutationObserver(()=>decorate()).observe(document.body,{childList:true,subtree:true})};
  if(document.body)start();else document.addEventListener('DOMContentLoaded',start);
})();
