import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { STLLoader } from 'three/addons/loaders/STLLoader.js';

const modal = document.getElementById('viewer-modal');
const container = document.getElementById('viewer-canvas');
const statusText = document.getElementById('viewer-status');
const titleText = document.getElementById('viewer-title');

let renderer;
let scene;
let camera;
let controls;
let currentMesh;
let animationId;

function setup() {
  renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(window.devicePixelRatio);
  container.appendChild(renderer.domElement);

  scene = new THREE.Scene();
  scene.background = new THREE.Color('#0f172a');

  camera = new THREE.PerspectiveCamera(45, 1, 0.1, 10000);
  camera.up.set(0, 0, 1);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;

  scene.add(new THREE.HemisphereLight('#e0f2fe', '#1e293b', 1.4));
  const keyLight = new THREE.DirectionalLight('#ffffff', 1.6);
  keyLight.position.set(1, -1.5, 2);
  scene.add(keyLight);

  const grid = new THREE.GridHelper(250, 25, '#475569', '#1e293b');
  grid.rotation.x = Math.PI / 2;
  scene.add(grid);

  window.addEventListener('resize', resize);
}

function resize() {
  if (!renderer) return;
  const { clientWidth, clientHeight } = container;
  renderer.setSize(clientWidth, clientHeight);
  camera.aspect = clientWidth / Math.max(clientHeight, 1);
  camera.updateProjectionMatrix();
}

function animate() {
  animationId = requestAnimationFrame(animate);
  controls.update();
  renderer.render(scene, camera);
}

function frame(geometry) {
  geometry.computeBoundingBox();
  geometry.computeBoundingSphere();
  const box = geometry.boundingBox;
  const center = new THREE.Vector3();
  box.getCenter(center);
  const radius = geometry.boundingSphere.radius || 50;

  controls.target.set(center.x, center.y, center.z);
  camera.position.set(center.x + radius * 1.6, center.y - radius * 2.2, center.z + radius * 1.4);
  camera.near = radius / 100;
  camera.far = radius * 100;
  camera.updateProjectionMatrix();

  const size = new THREE.Vector3();
  box.getSize(size);
  statusText.textContent = `${size.x.toFixed(1)} x ${size.y.toFixed(1)} x ${size.z.toFixed(1)} mm`;
}

async function open(url, title) {
  modal.hidden = false;
  titleText.textContent = title || '3D preview';
  statusText.textContent = 'Loading model...';
  if (!renderer) setup();
  resize();

  if (currentMesh) {
    scene.remove(currentMesh);
    currentMesh.geometry.dispose();
    currentMesh = null;
  }

  cancelAnimationFrame(animationId);
  animate();

  try {
    const geometry = await new STLLoader().loadAsync(url);
    geometry.computeVertexNormals();
    currentMesh = new THREE.Mesh(
      geometry,
      new THREE.MeshStandardMaterial({ color: '#38bdf8', metalness: 0.1, roughness: 0.55 })
    );
    scene.add(currentMesh);
    frame(geometry);
  } catch (error) {
    statusText.textContent = `Could not load model: ${error.message || error}`;
  }
}

function close() {
  modal.hidden = true;
  cancelAnimationFrame(animationId);
}

document.getElementById('viewer-close').addEventListener('click', close);
modal.addEventListener('click', (event) => {
  if (event.target === modal) close();
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !modal.hidden) close();
});

window.openModelViewer = open;
