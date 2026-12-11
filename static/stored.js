// Browser storage is outside data: a value another version wrote, or a broken one, falls back instead of stopping the page.
function stored(storage,key,fallback){try{const v=JSON.parse(storage.getItem(key));
return v!==null&&typeof v===typeof fallback||fallback===null&&Array.isArray(v)?v:fallback;}catch(e){return fallback;}}
