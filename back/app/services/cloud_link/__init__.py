"""This copy of Postory working with its user's account on Postory Cloud.

The user pastes one key. From then on the social accounts connected there can be published to from
here, posts, files, labels, folders and skills are the same in both, and AI runs on that account's
credits unless this server has keys of its own.

This side does all the work: it reads what changed there, puts it here, and sends what changed here
(``sync``). ``SyncAlias`` pairs a record's two ids and remembers what each side held after the last
exchange, so a change is told from an echo without a clock.

``client``    the wire                  ``posts``       a post: its content, and who wins
``link``      making and ending a link  ``deliveries``  a post's queue on the cloud's accounts
``accounts``  the cloud's accounts      ``records``     labels, folders, skills, files
"""
