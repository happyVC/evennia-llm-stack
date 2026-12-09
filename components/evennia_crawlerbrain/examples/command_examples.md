# CrawlerBrain v2 Command Examples

```text
crawler/actions
crawler/actions needs
crawler/status Miko
crawler/needs Miko
crawler/setneed Miko hunger = 95
crawler/weight Miko needs.sleep = 2
crawler/patch Miko = {"action_weight_patch": {"activity.deliver_note": 2.5}, "daily_plan": [{"action_id": "needs.sleep", "note": "recover after errands"}]}
crawler/plan Miko
crawler/scores Miko
crawler/tick Miko
crawler/clear Miko = cooldowns
```

`crawler/scores` shows the top utility candidates and rejection reasons. For
example, `needs.eat` is rejected when the current room lacks the `food_source`
affordance.

`crawler/patch` is the safe LLM-facing edit path for action weights and daily
plans. It validates action ids and does not accept raw Evennia commands.
