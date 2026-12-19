/**
 * Keeps React and the browser's page translator on one page (facebook/react#11538).
 *
 * Chrome's translator puts a `<font>` before each text node and removes the node;
 * React still holds it. Left alone, a later insertBefore/removeChild throws
 * "NotFoundError: ... not a child of this node" and takes the page down, and what
 * React then says of that text is lost: a new value is written into the removed node
 * ("Pay $29.99 and start" stayed "Pay  and start"), a deleted text's translation
 * stays on the page, and a node meant to go before it lands at the end.
 *
 * The translator marks <html> `translated-ltr` / `translated-rtl` before its first
 * swap, so nothing but that class is watched until then. From then on each removed
 * text is paired with its `<font>`: a text React changes takes its place back (in English
 * and true; Google leaves it so), and insertBefore / removeChild act on the `<font>`.
 *
 * With no pair (another extension) the wrappers still never throw and never lie:
 * the node is detached from its real parent, or appended to the intended one. A
 * silent no-op made callers that retry until it holds spin into a stack overflow.
 * They call the captured originals, so the fallback cannot re-enter.
 *
 * Inline in <head> (`app/layout.tsx`): it must run before hydration. Plain ES5,
 * no compiler touches it.
 */
export const TRANSLATED_DOM_GUARD_SCRIPT = `(function(){
if(typeof Node!=="function"||!Node.prototype)return;
var P=Node.prototype,ir=P.insertBefore,rc=P.removeChild,ac=P.appendChild;
var pairs=typeof WeakMap==="function"?new WeakMap():null;
function shown(n){var f=pairs&&n&&n.nodeType===3&&!n.parentNode?pairs.get(n):null;return f&&f.parentNode?f:null;}
P.insertBefore=function(n,r){
if(r&&r.parentNode!==this){try{var f=shown(r);return f&&f.parentNode===this&&f!==n?ir.call(this,n,f):ac.call(this,n)}catch(e){return n}}
return ir.apply(this,arguments);};
P.removeChild=function(c){
if(c&&c.parentNode!==this){try{var f=shown(c);if(f)rc.call(f.parentNode,f);else if(c.parentNode)rc.call(c.parentNode,c)}catch(e){}return c;}
return rc.apply(this,arguments);};
if(!pairs||typeof MutationObserver!=="function")return;
var root=document.documentElement,on=false;
function isOn(){return /(^| )translated-(ltr|rtl)( |$)/.test(root.className);}
var texts=new MutationObserver(function(ms){for(var i=0;i<ms.length;i++){var t=ms[i].target,f=shown(t);if(f){ir.call(f.parentNode,t,f);rc.call(f.parentNode,f);}}});
var swaps=new MutationObserver(function(ms){for(var i=0;i<ms.length;i++){var m=ms[i],t=m.removedNodes[0];
if(!t||t.nodeType!==3||t.parentNode)continue;
var f=m.previousSibling;if(!f||f.nodeName!=="FONT")continue;
pairs.set(t,f);texts.observe(t,{characterData:true});}});
function start(){if(on||!isOn())return;on=true;swaps.observe(root,{childList:true,subtree:true});}
new MutationObserver(start).observe(root,{attributes:true,attributeFilter:["class"]});
start();
})();`;
