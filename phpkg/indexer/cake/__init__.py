"""
CakePHP 2 call-graph resolution.

Kept beside the Laravel resolvers rather than merged with them: the two stacks
name their collaborators in opposite ways. Laravel asks the container by class
(`app(Foo::class)`); CakePHP 2 reaches through convention-bound magic
properties (`$this->User->Managerole->find()`), where the alias resolves via
$uses / loadModel() / controller-name inflection / model associations.
"""
