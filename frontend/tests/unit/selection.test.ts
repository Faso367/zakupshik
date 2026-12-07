import { readFileSync } from 'node:fs'
import * as Vue from 'vue'
import { compileScript, parse } from 'vue/compiler-sfc'
import { transform } from 'esbuild'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../app/api/client'
import { createSelectionStore, selectionErrorMessage } from '../../app/composables/useSelection'
import type { components } from '../../app/api/generated/schema'
import { createSessionStore } from '../../app/utils/sessionState'

type Selection = components['schemas']['SelectionResponse']
const base = 'http://127.0.0.1:8080'
const sessionPath = '/api/session'
const selectionPath = '/api/me/selection'
const itemPath = (id: string) => `${selectionPath}/items/${id}`
const fixtures = JSON.parse(readFileSync(new URL('../../../contracts/examples/fixtures.json', import.meta.url), 'utf8'))
const east = fixtures.offers.a_east
const west = fixtures.offers.a_west
const sugar = fixtures.offers.a_sugar
const flourB = fixtures.offers.b_flour
const anna = { buyer: fixtures.buyers.anna, csrf_token: 'a'.repeat(64) }
const boris = { buyer: fixtures.buyers.boris, csrf_token: 'b'.repeat(64) }
const guest = { buyer: null, csrf_token: 'g'.repeat(64) }
const failed = () => Response.json({ error: { code: 'offer_not_found', message: 'Предложение не найдено.' } }, { status: 404 })

function selection(...offers: Array<typeof east>): Selection {
  const groups: Selection['groups'] = []
  for (const offer of offers) {
    const products: components['schemas']['ProductResponse'][] = Object.values(fixtures.products)
    const product = products.find(item => item.id === offer.supplier_product_id)!
    const supplier = product.supplier_id === fixtures.suppliers.a.id ? fixtures.suppliers.a : fixtures.suppliers.b
    let group = groups.find(item => item.supplier.id === supplier.id)
    if (!group) {
      group = { supplier, items: [] }
      groups.push(group)
    }
    group.items.push({ offer, product, selected: true, contact: null, comment_count: 0,
      contact_status: 'not_contacted', assessment: { result: 'eligible', minimum: 'not_requested', delivery: 'not_requested' } })
  }
  return { groups, total_companies: groups.length, filtered_companies: groups.length, can_compare: groups.length >= 2 }
}

const scopes: Vue.EffectScope[] = []

async function setup(respond: (request: Request) => Promise<Response> | Response, initial = selection()) {
  let first = true
  const fetch = vi.fn(async (request: Request) => {
    const pathname = new URL(request.url).pathname
    if (pathname === sessionPath && request.method === 'GET') return Response.json(anna)
    if (first && request.method === 'GET' && pathname === selectionPath) {
      first = false
      return Response.json(initial)
    }
    return respond(request)
  })
  const client = createApiClient({ fetch })
  const session = createSessionStore(client)
  await session.ensureSession()
  const scope = Vue.effectScope()
  scopes.push(scope)
  const store = scope.run(() => createSelectionStore(client, session))!
  await store.load()
  return { fetch, session, store }
}

beforeEach(() => vi.stubGlobal('location', { origin: base }))
afterEach(() => {
  for (const scope of scopes.splice(0)) scope.stop()
  vi.unstubAllGlobals()
})

interface TestNode {
  type: string
  parent?: TestNode
  children: TestNode[]
  attributes: Record<string, unknown>
}

function node(type: string): TestNode {
  return { type, children: [], attributes: {} }
}

const renderer = Vue.createRenderer<TestNode, TestNode>({
  createElement: node,
  createText: () => node('#text'),
  createComment: () => node('#comment'),
  parentNode: current => current.parent ?? null,
  nextSibling: current => current.parent?.children[current.parent.children.indexOf(current) + 1] ?? null,
  setText: () => {},
  setElementText: () => {},
  insert: (child, parent, anchor) => {
    child.parent = parent
    parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, child)
  },
  remove: child => {
    if (child.parent) child.parent.children.splice(child.parent.children.indexOf(child), 1)
  },
  patchProp: (current, key, _previous, next) => { current.attributes[key] = next },
})

async function mountActions(store: Awaited<ReturnType<typeof setup>>['store'], session: ReturnType<typeof createSessionStore>) {
  // Compile the actual SFC to use Vue events and props in the Node Vitest suite.
  const filename = 'OfferActions.vue'
  const source = readFileSync(new URL(`../../app/components/selection/${filename}`, import.meta.url), 'utf8')
  const script = compileScript(parse(source, { filename }).descriptor, { id: filename, inlineTemplate: true })
  const { code } = await transform(script.content, { loader: 'ts', format: 'cjs' })
  const module = { exports: {} as { default: Vue.Component } }
  const imports: Record<string, unknown> = {
    vue: Vue,
    '#app': { useRoute: () => ({ fullPath: '/' }) },
    '../../composables/useSelection': { useSelection: () => store, selectionErrorMessage },
    '../../composables/useSession': { useSession: () => ({ ...session, requireBuyer: async () => true }) },
  }
  new Function('require', 'module', code)((id: string) => imports[id], module)
  const root = node('root')
  const app = renderer.createApp({ render: () => Vue.h('div', [east, west].map(offer => Vue.h(module.exports.default, {
    offerId: offer.id, supplierProductId: offer.supplier_product_id, warehouse: offer.warehouse,
    companyName: fixtures.suppliers.a.name, productName: fixtures.products.a_flour.name,
  }))) })
  app.mount(root)
  return { buttons: root.children[0]!.children.filter(child => child.type === 'button'), unmount: () => app.unmount() }
}

describe('F05 selection', () => {
  it('U09 names the second warehouse and writes only its offer UUID', async () => {
    const { fetch, session, store } = await setup(request => {
      expect(new URL(request.url).pathname).toBe(itemPath(west.id))
      expect(request.headers.get('X-CSRF-Token')).toBe(anna.csrf_token)
      return Response.json(request.method === 'PUT' ? selection(east, west) : selection(east))
    }, selection(east))
    const { buttons, unmount } = await mountActions(store, session)
    try {
      const [first, second] = buttons
      expect(first!.attributes['aria-label']).toBe('Убрать из подборки: Поставщик А, Мука пшеничная, склад Восточный')
      expect(second!.attributes['aria-label']).toBe('Добавить в подборку: Поставщик А, Мука пшеничная, склад Западный')
      const click = () => (second!.attributes.onClick as () => Promise<void>)()
      await click()
      await Vue.nextTick()
      expect(first!.attributes['aria-pressed']).toBe(true)
      expect(second!.attributes['aria-pressed']).toBe(true)
      expect(store.totalCompanies.value).toBe(1)
      await click()
      await Vue.nextTick()
      expect(first!.attributes['aria-pressed']).toBe(true)
      expect(second!.attributes['aria-pressed']).toBe(false)
      expect(fetch.mock.calls.slice(2).map(([request]) => request.method)).toEqual(['PUT', 'DELETE'])
    } finally {
      unmount()
    }
  })

  it('applies full responses in order and counts unique companies', async () => {
    const answers = [selection(east), selection(east, sugar), selection(east, sugar, flourB)]
    const { store } = await setup(() => Response.json(answers.shift()))
    const counts = await Promise.all([east, sugar, flourB].map(async (offer) => {
      await store.setSelected(offer.id, true)
      return store.totalCompanies.value
    }))
    expect(counts).toEqual([1, 1, 2])
    expect(store.groups.value.map(group => group.items.map(item => item.offer.id)))
      .toEqual([[east.id, sugar.id], [flourB.id]])
    expect(store.canCompare.value).toBe(true)
  })

  it('restores a rejected offer from GET and permits retry', async () => {
    let reject = true
    const { fetch, store } = await setup(request => {
      if (request.method === 'GET') return Response.json(selection(east))
      if (reject) return failed()
      return Response.json(selection(east, west))
    }, selection(east))
    const change = store.setSelected(west.id, true)
    expect(store.isSelected(west.id)).toBe(true)
    await expect(change).rejects.toMatchObject({ status: 404, code: 'offer_not_found' })
    expect(fetch.mock.calls.at(-1)?.[0].method).toBe('GET')
    expect(store.isSelected(west.id)).toBe(false)
    expect(store.isOfferPending(west.id)).toBe(false)
    expect(store.isSelected(east.id)).toBe(true)
    reject = false
    await expect(store.setSelected(west.id, true)).resolves.toBe(true)
    expect(store.isSelected(west.id)).toBe(true)
  })

  it('changes and restores the negotiation status by product UUID', async () => {
    const id = east.supplier_product_id
    const { store } = await setup(async (request) => {
      expect(new URL(request.url).pathname).toBe(`/api/supplier-products/${id}/contact-status`)
      const { status } = await request.json()
      return status === 'declined' ? failed() : Response.json({ supplier_product_id: id, status })
    }, selection(east, west, sugar))
    await store.setContactStatus(id, 'in_contact')
    expect(store.contactStatusFor(east.supplier_product_id)).toBe('in_contact')
    expect(store.contactStatusFor(west.supplier_product_id)).toBe('in_contact')
    expect(store.contactStatusFor(sugar.supplier_product_id)).toBe('not_contacted')
    const rejected = store.setContactStatus(id, 'declined')
    expect(store.contactStatusFor(id)).toBe('declined')
    await expect(rejected).rejects.toMatchObject({ status: 404 })
    expect(store.contactStatusFor(id)).toBe('in_contact')
    expect(store.isStatusPending(id)).toBe(false)
  })

  it('clears records on logout and ignores the earlier response after another login', async () => {
    const delayed = Promise.withResolvers<Response>()
    const started = Promise.withResolvers<void>()
    const { session, store } = await setup(request => {
      const path = new URL(request.url).pathname
      if (path === sessionPath) return Response.json(request.method === 'POST' ? boris : guest)
      if (path === selectionPath) return Response.json(selection(flourB))
      started.resolve()
      return delayed.promise
    }, selection(east, sugar))
    const change = store.setSelected(west.id, true)
    await started.promise
    await session.logout()
    expect(store.totalCompanies.value).toBe(0)
    expect(store.contactStatusFor(east.supplier_product_id, 'in_contact')).toBeNull()
    await session.login({ username: 'boris', password: 'demo' })
    await store.load()
    delayed.resolve(Response.json(selection(east, west, sugar)))
    await expect(change).resolves.toBe(false)
    expect(store.groups.value.flatMap(group => group.items.map(item => item.offer.id))).toEqual([flourB.id])
  })
})
