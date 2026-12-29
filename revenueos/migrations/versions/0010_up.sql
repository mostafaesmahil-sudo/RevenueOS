-- Money of days that the other file does not hold. It is no difference, so it has its own place.
alter table open_item drop constraint open_item_class_check;
alter table open_item add constraint open_item_class_check check (class in ('timing difference','unresolved variance','potential leakage','not card money','confirmed loss','no file for these days'));
