alter table open_item drop constraint open_item_class_check;
alter table open_item add constraint open_item_class_check check (class in ('timing difference','unresolved variance','potential leakage','not card money','confirmed loss'));
