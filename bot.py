import os, re, time, hashlib
from datetime import datetime, timezone
from typing import Any
from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Vera Merchant Engagement Bot", version="1.0.0")
START = time.time()
contexts: dict[tuple[str,str], dict] = {}
conversations: dict[str, dict] = {}
sent_keys: set[str] = set()

class ContextIn(BaseModel):
    scope: str
    context_id: str
    version: int = 1
    payload: dict[str, Any]
    delivered_at: str | None = None

class TickIn(BaseModel):
    now: str
    available_triggers: list[str] = Field(default_factory=list)

class ReplyIn(BaseModel):
    conversation_id: str
    merchant_id: str | None = None
    customer_id: str | None = None
    from_role: str
    message: str
    received_at: str | None = None
    turn_number: int = 1

def get(scope, cid):
    item = contexts.get((scope, str(cid)))
    return item["payload"] if item else None

def clean(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()

def first_name(m):
    ident=m.get("identity",{})
    return clean(ident.get("owner_first_name") or ident.get("name") or "there").split()[0]

def lang_hint(m, c=None):
    p=(c or {}).get("identity",{}).get("language_pref","")
    langs=m.get("identity",{}).get("languages",[])
    return "hi" in str(p).lower() or "hi" in langs

def money_offer(m, cat):
    active=[o.get("title") for o in m.get("offers",[]) if o.get("status")=="active" and o.get("title")]
    if active: return active[0]
    catalog=cat.get("offer_catalog",[])
    return catalog[0].get("title") if catalog else ""

def digest_item(cat, trg):
    p=trg.get("payload",{})
    wanted=p.get("top_item_id") or p.get("digest_item_id")
    for d in cat.get("digest",[]):
        if d.get("id")==wanted: return d
    return next(iter(cat.get("digest",[])),{})

def compose(cat,m,trg,c=None):
    kind=clean(trg.get("kind")).lower()
    ident=m.get("identity",{}); name=clean(ident.get("name") or "there")
    owner=first_name(m); locality=clean(ident.get("locality")); city=clean(ident.get("city"))
    perf=m.get("performance",{}); signals=m.get("signals",[])
    p=trg.get("payload",{}); agg=m.get("customer_aggregate",{})
    customer=bool(c) or trg.get("scope")=="customer"
    lang=lang_hint(m,c)
    offer=money_offer(m,cat)
    voice=cat.get("voice",{})
    if customer and c:
        cn=clean(c.get("identity",{}).get("name") or "there")
        state=c.get("state","")
        pref=c.get("preferences",{}).get("preferred_slots","")
        consent=c.get("consent",{}).get("scope",[])
        if not consent or not any(x in consent for x in ["recall_reminders","appointment_reminders","promotional_updates","service_updates"]):
            return None
        if kind in ("recall_due","customer_lapsed_soft","customer_lapsed_hard","chronic_refill_due"):
            due=clean(p.get("due_date") or p.get("run_out_date"))
            service=clean(p.get("service_due") or p.get("medicine") or p.get("service") or "your next visit")
            slot=clean(p.get("available_slot") or p.get("slot"))
            if lang:
                body=f"Namaste {cn}, {name} se. Aapka {service} follow-up due hai"
                if due: body+=f" ({due})"
                if offer: body+=f". {offer} available hai"
                if slot: body+=f"; {slot} ka slot bhi available hai"
                body+=". Kya main aapke liye appointment check karun? Reply YES."
            else:
                body=f"Hi {cn}, {name} here. Your {service} follow-up is due"
                if due: body+=f" ({due})"
                if offer: body+=f". We currently have {offer}"
                if slot: body+=f", including {slot}"
                body+=". Would you like me to check an appointment? Reply YES."
            return dict(body=body,cta="binary",send_as="merchant_on_behalf",suppression_key=trg.get("suppression_key",""),rationale="Customer-facing reminder uses the pushed due information, an active offer where available, and the customer's consent/preferences.")
        if kind in ("appointment_tomorrow","trial_followup"):
            appt=clean(p.get("appointment_time") or p.get("slot") or p.get("date"))
            body=f"Hi {cn}, a quick reminder from {name}"
            if appt: body+=f": your appointment is {appt}"
            body+=". Reply YES if everything is still convenient."
            return dict(body=body,cta="binary",send_as="merchant_on_behalf",suppression_key=trg.get("suppression_key",""),rationale="Appointment follow-up anchored to the trigger's scheduled details.")
        return None

    # Merchant-facing routing: make the event and its verifiable data the opening hook.
    if kind in ("research_digest","research_digest_release","category_research_digest_release"):
        d=digest_item(cat,trg); title=clean(d.get("title") or p.get("title"))
        source=clean(d.get("source")); summary=clean(d.get("summary"))
        if not title: return None
        body=f"{owner}, {cat.get('display_name',cat.get('slug','category'))} update: {title}."
        if summary: body+=" "+summary[:210]
        if source: body+=f" Source: {source}."
        body+=" Want me to turn this into a short customer-facing update?"
        rationale="Research trigger is tied to a category digest item and its supplied source; offers a low-effort reuse step."
        cta="open_ended"
    elif kind in ("regulation_change","compliance_alert","supply_alert"):
        d=digest_item(cat,trg); title=clean(d.get("title") or p.get("title") or p.get("change"))
        deadline=clean(p.get("deadline_iso") or p.get("deadline"))
        if not title: title="a compliance update relevant to your category"
        body=f"{owner}, a compliance update needs a look: {title}."
        if deadline: body+=f" The supplied deadline is {deadline}."
        body+=" Want me to summarize the required next steps from the provided guidance?"
        rationale="Compliance message foregrounds the actual supplied change and deadline without inventing legal advice."
        cta="open_ended"
    elif kind in ("perf_dip","seasonal_perf_dip"):
        delta=perf.get("delta_7d",{}); vals=[]
        for key,label in (("views_pct","views"),("calls_pct","calls"),("ctr_pct","CTR")):
            v=delta.get(key)
            if isinstance(v,(int,float)) and v<0: vals.append(f"{label} {abs(v)*100:.0f}% down")
        metric=", ".join(vals) or "your recent performance has softened"
        body=f"{owner}, your {m.get('category_slug','business')} snapshot shows {metric}."
        if perf.get("calls") is not None: body+=f" Current 30-day calls: {perf['calls']}."
        if locality: body+=f" For {locality}, I'd first review your listing and recent posts before spending more."
        body+=" Want me to identify the quickest fix from your current profile signals?"
        rationale="Performance dip is quantified from the latest pushed snapshot and paired with a practical diagnostic next step."
        cta="open_ended"
    elif kind in ("perf_spike","milestone_reached"):
        metric=clean(p.get("metric") or p.get("milestone") or p.get("description"))
        if not metric:
            metric=f"{perf.get('views','your profile')} views" if perf.get("views") is not None else "your latest performance"
        body=f"{owner}, a positive signal in your latest snapshot: {metric}."
        if perf.get("calls") is not None: body+=f" You've recorded {perf['calls']} calls in the {perf.get('window_days',30)}-day window."
        body+=" Want me to suggest one way to build on this momentum?"
        rationale="Acknowledges the positive internal trigger using only the latest available merchant metrics."
        cta="open_ended"
    elif kind in ("competitor_opened","competitor_activity"):
        comp=clean(p.get("competitor_name") or p.get("name")); dist=clean(p.get("distance") or p.get("distance_km"))
        body=f"{owner}, a new nearby competitor"
        if comp: body+=f" ({comp})"
        if dist: body+=f" at {dist} km"
        body+=" has appeared in the local market signal."
        body+=f" Your own listing in {locality or city} is the part we can strengthen first. Want a quick profile comparison?"
        rationale="Uses only competitor details present in the trigger and directs attention to controllable listing improvements."
        cta="open_ended"
    elif kind in ("festival_upcoming","weather_heatwave","local_news_event","category_trend_movement","ipl_match_today"):
        event=clean(p.get("event") or p.get("title") or p.get("headline") or p.get("description") or kind.replace("_"," "))
        date=clean(p.get("date") or p.get("event_date"))
        body=f"{owner}, a timely local signal: {event}"
        if date: body+=f" ({date})"
        body+="."
        if offer: body+=f" You already have {offer} active"
        body+=". Want me to shape a category-appropriate post or message around this?"
        rationale="Connects the external event to an existing offer only when one is active; avoids unsupported market claims."
        cta="open_ended"
    elif kind in ("review_theme_emerged","review_pattern"):
        theme=clean(p.get("theme") or p.get("keyword") or p.get("topic"))
        count=p.get("count") or p.get("review_count")
        body=f"{owner}, a review pattern is worth checking"
        if theme: body+=f": customers are mentioning “{theme}”"
        if count: body+=f" ({count} reviews in the supplied signal)"
        body+=". Want me to draft a measured public response and a simple operational fix?"
        rationale="Review-theme message uses the actual theme/count in the trigger and offers both response and action."
        cta="open_ended"
    elif kind in ("dormant_with_vera","curious_ask_due","scheduled_recurring"):
        hist=m.get("conversation_history",[])
        recent=clean(hist[-1].get("body")) if hist else ""
        if recent and kind=="dormant_with_vera":
            body=f"{owner}, picking up from our last Vera touch: {recent[:100]}. What would be most useful to tackle this week?"
        elif offer:
            body=f"Hi {owner} — quick operator question: which service is getting the most enquiries at {name} this week? I can turn your answer into a sharper post around {offer}."
        else:
            body=f"Hi {owner} — quick question: which service is getting the most enquiries at {name} this week? I can turn your answer into a customer-ready post."
        rationale="Curiosity-led check-in asks one low-effort question and offers a concrete content deliverable."
        cta="open_ended"
    elif kind in ("renewal_due","subscription_expiry"):
        days=m.get("subscription",{}).get("days_remaining")
        body=f"{owner}, your {m.get('subscription',{}).get('plan','current')} plan renewal is approaching"
        if days is not None: body+=f" — {days} days remaining"
        body+=". Want me to walk you through the renewal options?"
        rationale="Renewal nudge is based on the merchant's current subscription status and days remaining."
        cta="binary"
    else:
        # Generic fallback only when a meaningful trigger payload exists.
        detail=clean(p.get("description") or p.get("topic") or p.get("metric_or_topic"))
        if not detail: return None
        body=f"{owner}, a quick update on {detail}: I can help you decide the most useful next step for {name}. Want me to take a look?"
        rationale="Fallback is anchored to the trigger payload and asks permission before proceeding."
        cta="open_ended"

    return dict(body=body,cta=cta,send_as="vera",suppression_key=trg.get("suppression_key",""),rationale=rationale)

@app.get("/v1/healthz")
async def healthz():
    counts={k:0 for k in ("category","merchant","customer","trigger")}
    for (scope,_),_v in contexts.items():
        if scope in counts: counts[scope]+=1
    return {"status":"ok","uptime_seconds":int(time.time()-START),"contexts_loaded":counts}

@app.get("/v1/metadata")
async def metadata():
    return {"team_name":os.getenv("TEAM_NAME","Yash Kumar"),"team_members":[os.getenv("TEAM_MEMBER","Yash Kumar")],
            "model":"deterministic-contextual-composer","approach":"trigger-routed rule composer with context-grounded personalization, consent checks, deduplication and multi-turn intent handling",
            "contact_email":os.getenv("CONTACT_EMAIL",""),"version":"1.0.0","submitted_at":datetime.now(timezone.utc).isoformat()}

@app.post("/v1/context")
async def push_context(body: ContextIn):
    if body.scope not in {"category","merchant","customer","trigger"}:
        return {"accepted":False,"reason":"invalid_scope","details":"scope must be category, merchant, customer, or trigger"}
    key=(body.scope,body.context_id); old=contexts.get(key)
    if old and old["version"]>=body.version:
        return {"accepted":False,"reason":"stale_version","current_version":old["version"]}
    contexts[key]={"version":body.version,"payload":body.payload}
    return {"accepted":True,"ack_id":"ack_"+hashlib.sha1(f"{body.scope}:{body.context_id}:{body.version}".encode()).hexdigest()[:12],
            "stored_at":datetime.now(timezone.utc).isoformat()}

@app.post("/v1/tick")
async def tick(body: TickIn):
    actions=[]
    for tid in body.available_triggers:
        trg=get("trigger",tid)
        if not trg: continue
        mid=trg.get("merchant_id") or trg.get("payload",{}).get("merchant_id")
        m=get("merchant",mid) if mid else None
        if not m: continue
        cat=get("category",m.get("category_slug"))
        if not cat: continue
        cid=trg.get("customer_id")
        c=get("customer",cid) if cid else None
        result=compose(cat,m,trg,c)
        if not result or not clean(result.get("body")): continue
        dedup=result.get("suppression_key") or tid
        if dedup in sent_keys: continue
        conv=f"conv_{mid}_{tid}"
        sent_keys.add(dedup)
        conversations[conv]={"merchant_id":mid,"customer_id":cid,"trigger_id":tid,"turns":[{"role":"bot","body":result["body"]}],"last_body":result["body"],"auto_reply_count":0}
        actions.append({"conversation_id":conv,"merchant_id":mid,"customer_id":cid,"send_as":result["send_as"],"trigger_id":tid,
                        "template_name":"vera_engagement_v1","template_params":[first_name(m),clean(trg.get("kind"))],
                        **result})
        if len(actions)>=20: break
    return {"actions":actions}

@app.post("/v1/reply")
async def reply(body: ReplyIn):
    state=conversations.setdefault(body.conversation_id,{"merchant_id":body.merchant_id,"customer_id":body.customer_id,"turns":[],"auto_reply_count":0})
    msg=clean(body.message); low=msg.lower()
    turns=state["turns"]; turns.append({"role":body.from_role,"body":msg})
    if len(turns)>=3 and msg and sum(1 for t in turns if t.get("role")==body.from_role and t.get("body")==msg)>=2:
        state["auto_reply_count"]+=1
    auto_terms=("thank you for contacting","thanks for contacting","team will get back","hamari team tak","automated assistant","auto-reply","your call is important")
    if any(x in low for x in auto_terms): state["auto_reply_count"]+=1
    if any(x in low for x in ("stop","unsubscribe","not interested","no thanks","don't message","do not contact","mat bhejo","nahi chahiye")):
        return {"action":"end","rationale":"Respecting an explicit opt-out or decline; ending without another promotional message."}
    if state["auto_reply_count"]>=2:
        return {"action":"end","rationale":"Repeated/canned auto-reply pattern detected; stopping to avoid wasting the merchant's time."}
    intent=("yes","yeah","yep","go ahead","let's do it","lets do it","interested","sign me up","join magicpin","please proceed","करो","haan","हाँ")
    if any(x in low for x in intent):
        response="Great — I'll move this forward. Please share the one detail needed to complete the next step, and I'll keep it focused."
        return {"action":"send","body":response,"cta":"open_ended","rationale":"Explicit positive intent detected; switching from qualification to execution instead of restarting the pitch."}
    if any(x in low for x in ("price","cost","how much","details","what is","explain")):
        return {"action":"send","body":"Fair question. I’ll keep it specific to your current plan and active offers rather than guess. Which part would you like clarified first?","cta":"open_ended","rationale":"Acknowledges the question and avoids inventing pricing or product details not present in the pushed context."}
    if any(x in low for x in ("later","busy","not now","call later","baad mein","बाद में")):
        return {"action":"wait","wait_seconds":1800,"rationale":"Merchant requested a later follow-up; backing off for 30 minutes."}
    if body.from_role=="customer":
        return {"action":"send","body":"Thanks for letting us know. The team will help with the details; if your preferred time changes, just reply here.","cta":"none","rationale":"Customer-facing acknowledgement without adding an unsolicited offer."}
    return {"action":"send","body":"Got it. To make the next step useful, could you share the one detail you have in mind? I’ll use that to tailor the recommendation.","cta":"open_ended","rationale":"Acknowledges the reply and asks one focused follow-up instead of repeating the original message."}

@app.post("/v1/teardown")
async def teardown():
    contexts.clear(); conversations.clear(); sent_keys.clear()
    return {"ok":True,"cleared":True}
